#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""失败事件对齐（描述性，不做任何检验）。

起因（2026-12-03 外部评审 §5）：D2a 的 meta 只有轮末聚合的 fail 计数，
KS 五轮 120 / 704 / 112 / 669 / 120 分成两档，副本变更次数却相同，
解释不了这个分叉；要查机理得把每次失败的时间戳与 Pod 终止时刻对齐。

本脚本消费 hack/benchmark.sh --telemetry 产出的三份文件（契约见
docs/benchmark/failure-telemetry.md），把三路时间统一换算到
meta.started_at 的相对秒：

  run-NN.failures.jsonl  逐条失败事件（ts / kind / status）
  run-NN.csv             replicas 下降点（缩容事件时刻的代理）
  run-NN.pod-events.json kubelet Killing / replicaset SuccessfulDelete

只报数、报方向、报时间差。**不做检验、不升格为主结论**：D2a 的判定线
只有协议 §4 的副本-分钟符号检验，§5.4 明写统计部分只做那一件事。
这节输出是给下一份协议的"方差从哪来"提供线索，不是给 D2a 补判定。

用法：
  python hack/d2a_failalign.py --run docs/benchmark/d2a/run-02
  python hack/d2a_failalign.py --dir docs/benchmark/d2a [--window 30]
  python hack/d2a_failalign.py --dir docs/benchmark/telemetry-pilot --scope
  python hack/d2a_failalign.py --selftest          # 合成数据自测，CI 跑这个

--scope 是稳定窗口扫描协议登记的统计段：窗口内（0 <= t <= duration，
相对 meta.started_at）的失败数进主指标，预热期 t < 0 单独列、不进判定线。
起因见 telemetry-pilot-results.md §6：轮末累计 fail 含预热期，而预热长度
随 Pod 调度波动，把这块环境抖动混进方差会淹没窗口效应。
"""

import argparse
import csv
import json
import os
import re
import statistics
import sys
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone

KINDS = (
    "connection_refused", "timeout", "eof", "dns", "network_other",
    "http_5xx", "http_4xx", "http_other",
)
TS_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:\d{2})$"
)


def parse_ts(s):
    """RFC3339 / RFC3339Nano -> Unix 秒。Go 的纳秒戳要截到 6 位，Python 的
    datetime.fromisoformat 吃不下 9 位小数。"""
    s = s.strip()
    m = TS_RE.match(s)
    if not m:
        raise ValueError("不是 RFC3339 时间戳: %r" % s)
    frac = (m.group(3) or "")[:7]  # "." + 最多 6 位
    tz = "+00:00" if m.group(4) == "Z" else m.group(4)
    dt = datetime.fromisoformat("%sT%s%s%s" % (m.group(1), m.group(2), frac, tz))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def read_meta(path):
    meta = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or "=" not in line:
                continue
            k, v = line.split("=", 1)
            meta[k.strip()] = v.strip()
    return meta


def read_scale_downs(path):
    """CSV 里 replicas 下降的采样点：缩容事件时刻的代理（秒级精度）。"""
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    downs = []
    for prev, cur in zip(rows, rows[1:]):
        try:
            a, b = int(prev["replicas"]), int(cur["replicas"])
            t = int(cur["ts"])
        except (ValueError, KeyError, TypeError):
            continue
        if b < a:
            downs.append((t, a, b))
    return downs


def read_failures(path, base):
    out = []
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
                t = parse_ts(e["ts"]) - base
                kind = e.get("kind", "unknown")
                status = int(e.get("status", 0))
            except (ValueError, KeyError, TypeError) as err:
                print("  ! %s:%d 事件行无法解析，跳过（%s）" % (os.path.basename(path), lineno, err),
                      file=sys.stderr)
                continue
            out.append((round(t, 3), kind, status))
    return sorted(out)


def read_pod_terminations(path, base):
    """kubelet 的 Killing（容器 SIGTERM）与 replicaset 的 SuccessfulDelete。
    同一个 Pod 可能两条都有，所以这里只做时刻列表，不当作独立失败计数。"""
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return []
    out = []
    for it in doc.get("items", []):
        if it.get("reason") not in ("Killing", "SuccessfulDelete"):
            continue
        raw = it.get("lastTimestamp") or it.get("eventTime") or it.get("firstTimestamp")
        if not raw:
            continue
        try:
            t = parse_ts(raw) - base
        except ValueError:
            continue
        name = (it.get("involvedObject") or {}).get("name", "")
        out.append((round(t, 3), it["reason"], name))
    return sorted(out)


def align(prefix, window=30):
    """返回 (result, lines)。无 telemetry 数据时返回 (None, 提示行)。"""
    meta_p, csv_p = prefix + ".meta.txt", prefix + ".csv"
    fail_p, pod_p = prefix + ".failures.jsonl", prefix + ".pod-events.json"
    name = os.path.basename(prefix)
    if not os.path.exists(fail_p):
        return None, ["%s: 无 telemetry 数据（采集时未加 --telemetry），跳过；"
                      "D2a 的 11 轮不回填" % name]
    for p in (meta_p, csv_p):
        if not os.path.exists(p):
            return None, ["%s: 缺 %s，无法对齐" % (name, os.path.basename(p))]

    meta = read_meta(meta_p)
    if "started_at" not in meta:
        return None, ["%s: meta 缺 started_at，无法确定时间基准" % name]
    base = parse_ts(meta["started_at"])
    failures = read_failures(fail_p, base)
    downs = read_scale_downs(csv_p)
    kills = read_pod_terminations(pod_p, base)

    # 逐条判窗口内，不去重：同一秒的多条失败都是独立观测。
    near_count = sum(
        1 for t, _k, _s in failures
        if any(abs(t - dt) <= window for dt, _a, _b in downs)
    )

    lines = []
    lines.append("=== %s (%s) ===" % (name, meta.get("arm", "?")))
    lines.append("started_at=%s  failures=%d  scale_downs=%d  pod_terminations=%d  window=±%ds"
                 % (meta["started_at"], len(failures), len(downs), len(kills), window))
    counts = Counter(k for _t, k, _s in failures)
    lines.append("kinds: " + ", ".join("%s=%d" % (k, counts.get(k, 0)) for k in KINDS)
                 + ("  (未知类别: %s)" % sorted(set(counts) - set(KINDS)) if set(counts) - set(KINDS) else ""))
    lines.append("缩容窗口（±%ds）内失败: %d / %d" % (window, near_count, len(failures)))
    for dt, a, b in downs:
        in_win = sum(1 for t, _k, _s in failures if abs(t - dt) <= window)
        if kills:
            nearest = min(kills, key=lambda x: abs(x[0] - dt))
            delta = nearest[0] - dt
            lines.append("  t=%ss %d->%d  窗口失败=%d  最近 Pod 终止=%+.1fs (%s %s)"
                         % (dt, a, b, in_win, delta, nearest[1], nearest[2]))
        else:
            lines.append("  t=%ss %d->%d  窗口失败=%d  最近 Pod 终止=n/a" % (dt, a, b, in_win))
    lines.append("只描述、不做检验：D2a 判定线只有协议 §4 的副本-分钟符号检验（§5.4）。")
    lines.append("SUMMARY run=%s arm=%s failures=%d scale_downs=%d near_window=%d pod_terminations=%d"
                 % (meta.get("run_id", name), meta.get("arm", "?"), len(failures),
                    len(downs), near_count, len(kills)))

    result = {
        "run": name,
        "arm": meta.get("arm", "?"),
        "failures": len(failures),
        "scale_downs": len(downs),
        "near_window": near_count,
        "pod_terminations": len(kills),
        "kinds": dict(counts),
    }
    return result, lines


def scope(prefix):
    """按 meta.started_at / duration 把失败事件切成三段（描述性）。

    窗口内（0 <= t <= duration）是稳定窗口扫描协议登记的主指标；预热期
    t < 0 单独列，不进任何判定线。t > duration 正常不该有，出现就报出来，
    因为它说明采集起点或日志抓取时点偏了。
    """
    meta_p, fail_p = prefix + ".meta.txt", prefix + ".failures.jsonl"
    if not os.path.exists(fail_p) or not os.path.exists(meta_p):
        return None
    meta = read_meta(meta_p)
    if "started_at" not in meta:
        return None
    base = parse_ts(meta["started_at"])
    duration = int(meta.get("duration", 1140))
    failures = read_failures(fail_p, base)
    pre = [(t, k) for t, k, _s in failures if t < 0]
    inside = [(t, k) for t, k, _s in failures if 0 <= t <= duration]
    post = [(t, k) for t, k, _s in failures if t > duration]
    return {
        "run": meta.get("run_id", os.path.basename(prefix)),
        "arm": meta.get("arm", "?"),
        "window_seconds": meta.get("window_seconds", "default"),
        "duration": duration,
        "total": len(failures),
        "pre": len(pre),
        "inside": len(inside),
        "post": len(post),
        "pre_kinds": dict(Counter(k for _t, k in pre)),
        "inside_kinds": dict(Counter(k for _t, k in inside)),
    }


def scope_lines(results):
    lines = [
        "| 轮 | 臂 | 窗口(s) | 总事件 | 预热期 t<0 | 窗口内 0..t_end | 窗口外 t>t_end | 窗口内 kind |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        kinds = ", ".join("%s=%d" % (k, v) for k, v in sorted(r["inside_kinds"].items())) or "-"
        lines.append("| %s | %s | %s | %d | %d | %d | %d | %s |"
                     % (r["run"], r["arm"], r["window_seconds"], r["total"],
                        r["pre"], r["inside"], r["post"], kinds))
    lines.append("")
    for arm in sorted(set(r["arm"] for r in results)):
        vals = [r["inside"] for r in results if r["arm"] == arm]
        if len(vals) > 1:
            m, sd = statistics.mean(vals), statistics.stdev(vals)
            lines.append("%s: n=%d 窗口内 %s 均值 %.1f sd %.1f CV %.3f"
                         % (arm, len(vals), "/".join(str(v) for v in vals),
                            m, sd, sd / m if m else 0.0))
        else:
            lines.append("%s: n=1 窗口内 %d（估不出方差）" % (arm, vals[0]))
    lines.append("窗口内 = 0 <= t <= meta.duration，相对 meta.started_at；"
                 "预热期单独列，不进判定线。只描述、不做检验。")
    return lines


def selftest():
    """合成一轮数据，断言时间换算、缩容窗口、事件计数都符合预期。
    不依赖集群，CI 的 docs 门直接跑。"""
    base_dt = datetime(2026, 12, 4, tzinfo=timezone.utc)

    def rfc(sec):
        return (base_dt + timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    with tempfile.TemporaryDirectory() as d:
        prefix = os.path.join(d, "run-99")
        with open(prefix + ".meta.txt", "w", encoding="utf-8") as f:
            f.write("run_id=99\narm=ks\npair=1\ntelemetry=1\n")
            f.write("started_at=%s\n" % rfc(0))
            f.write("duration=1140\n")
        with open(prefix + ".csv", "w", encoding="utf-8") as f:
            f.write("run_id,arm,ts,phase,replicas,desired,cpu_m,qps\n")
            for t, rep in ((0, 5), (395, 5), (400, 4), (690, 4), (700, 3), (1140, 3)):
                f.write("99,ks,%d,idle2,%d,%d,0,0\n" % (t, rep, rep))
        with open(prefix + ".failures.jsonl", "w", encoding="utf-8") as f:
            for t, kind, status in (
                (50.0, "http_5xx", 503),
                (399.5, "connection_refused", 0),
                (400.2, "eof", 0),
                (401.0, "connection_refused", 0),
                (1100.0, "timeout", 0),
            ):
                f.write(json.dumps({"ts": rfc(t), "kind": kind, "status": status}) + "\n")
        with open(prefix + ".pod-events.json", "w", encoding="utf-8") as f:
            json.dump({"items": [
                {"reason": "Killing", "lastTimestamp": rfc(399.0),
                 "involvedObject": {"name": "bench-ks-aaa"}},
                {"reason": "SuccessfulDelete", "lastTimestamp": rfc(702.5),
                 "involvedObject": {"name": "bench-ks-bbb"}},
                {"reason": "Started", "lastTimestamp": rfc(10.0),
                 "involvedObject": {"name": "bench-ks-aaa"}},
            ]}, f)

        result, lines = align(prefix)
        out = "\n".join(lines)
        print(out)
        assert result is not None, "对齐失败"
        expect = {"failures": 5, "scale_downs": 2, "near_window": 3, "pod_terminations": 2}
        for k, v in expect.items():
            assert result[k] == v, "%s: 期望 %d，实际 %r" % (k, v, result[k])
        assert "窗口失败=3" in out, "第一个缩容点窗口内应有 3 条失败"
        assert "t=400s 5->4" in out, "缩容点解析错误"
        assert result["kinds"]["connection_refused"] == 2, "分类计数错误"
        # 无 telemetry 的轮必须优雅跳过，不能报错（CI 对着历史目录跑也不该红）
        no_telemetry = os.path.join(d, "run-98")
        open(no_telemetry + ".meta.txt", "w").write("started_at=%s\n" % rfc(0))
        skipped, msg = align(no_telemetry)
        assert skipped is None and "无 telemetry 数据" in msg[0], "缺数据时应跳过"

        # --scope 口径：上面那轮 5 条全在 0..1140，预热期和窗口外都是 0
        s = scope(prefix)
        assert s is not None and (s["total"], s["pre"], s["inside"], s["post"]) == (5, 0, 5, 0), \
            "统计段切分错误：%r" % (s,)
        assert s["inside_kinds"]["connection_refused"] == 2, "窗口内分类计数错误"
        # 边界另造一轮：t<0 一条、t=0 与 t=duration 各一条算窗口内、t>duration 一条
        p2 = os.path.join(d, "run-97")
        with open(p2 + ".meta.txt", "w", encoding="utf-8") as f:
            f.write("run_id=97\narm=ks\ntelemetry=1\n")
            f.write("started_at=%s\n" % rfc(0))
            f.write("duration=100\n")
        with open(p2 + ".failures.jsonl", "w", encoding="utf-8") as f:
            for t in (-10, 0, 100, 101):
                f.write(json.dumps({"ts": rfc(t), "kind": "timeout", "status": 0}) + "\n")
        s2 = scope(p2)
        assert (s2["pre"], s2["inside"], s2["post"]) == (1, 2, 1), \
            "边界 t=0 / t=duration 归属错误：%r" % (s2,)
        assert s2["inside_kinds"]["timeout"] == 2, "窗口内分类计数错误"
        assert scope(no_telemetry) is None, "无事件流时 --scope 应跳过"
        lines = scope_lines([s, s2])
        assert any("CV" in l for l in lines), "分臂汇总应给出方差"
        print("selftest OK: 时间换算 / 分类计数 / 缩容窗口 / Pod 终止对齐 / "
              "统计段边界与方差 / 缺数据跳过 均通过")
        return 0


def main():
    ap = argparse.ArgumentParser(description="失败事件对齐（描述性，不做检验）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--run", help="单轮文件前缀，如 docs/benchmark/d2a/run-02")
    g.add_argument("--dir", help="目录下所有 run-*.meta.txt")
    g.add_argument("--selftest", action="store_true", help="合成数据自测")
    ap.add_argument("--window", type=int, default=30, help="缩容窗口半宽（秒），默认 30")
    ap.add_argument("--scope", action="store_true",
                    help="按 started_at/duration 统计窗口内失败数（扫描协议登记的口径）")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    if args.run:
        prefixes = [args.run]
    else:
        prefixes = sorted(
            os.path.join(args.dir, f[:-len(".meta.txt")])
            for f in os.listdir(args.dir) if f.startswith("run-") and f.endswith(".meta.txt")
        )

    if args.scope:
        results = [r for r in (scope(p) for p in prefixes) if r is not None]
        print("\n".join(scope_lines(results)))
        print()
        print("统计段完成：%d/%d 轮有 telemetry 事件流（其余跳过，不回填）"
              % (len(results), len(prefixes)))
        return 0

    ok = 0
    for p in prefixes:
        result, lines = align(p, args.window)
        print("\n".join(lines))
        print()
        if result:
            ok += 1
    print("对齐完成：%d/%d 轮有 telemetry 数据（其余为 D2a 历史轮，不回填）" % (ok, len(prefixes)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
