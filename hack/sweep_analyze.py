#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""稳定窗口扫描：分组描述统计（只描述，不做检验）。

协议见 docs/benchmark/stabilization-sweep.md，判定线在首轮采集前写死。
消费 hack/benchmark.sh --window N --telemetry 产出的每轮文件：

  run-S{window}-{n}.csv / .meta.txt / .failures.jsonl / .pod-events.json

复用 d2a_analyze 的长表指标与 §6 六条机器判废，再加协议登记的三条（#7
事件流残缺、#8 镜像与开关、#9 窗口值与 run_id 计划不符）。按 window_seconds
分组，输出每水平的副本-分钟与窗口内失败数，画成本对稳定性的前沿。

不宣告哪个窗口最优，不平滑、不插值、不挑点，不补 p 值。判定线里那两个
极差阈值由本脚本机械比对，结论措辞以结果文档为准。

用法：
  python hack/sweep_analyze.py --dir docs/benchmark/stabilization-sweep
  python hack/sweep_analyze.py --selftest
"""

import argparse
import json
import os
import re
import statistics
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import d2a_analyze as A
import d2a_failalign as F

# 协议 §3 登记的五个水平，判定线不许事后增删。
WINDOWS = (0, 30, 60, 120, 300)
EXPECTED_IMAGE = "kubestasis-demoapp:v2-telemetry"
PLAN_RE = re.compile(r"^S(\d+)-(\d+)$")
ANCHOR_RE = re.compile(r"^A(\d+)$")

# 协议 §4 锁定的阈值。2.0 约等于 D2a 每臂 σ≈0.9 的两倍；20 约等于
# pilot 窗口内失败数 σ≈23.3 的一倍。数值先于数据，见协议修订记录。
COST_SPREAD_MIN = 2.0
FAIL_SPREAD_MIN = 20
CV_SUPPLEMENT = 0.5
ROUNDS_BASE = 3
ROUNDS_MAX = 5


def planned_window(run_id, meta, arm, bad):
    """从 run_id 解析计划窗口，返回 (分组键, 计划值)。不符写进 bad。"""
    m = PLAN_RE.match(run_id)
    if m:
        plan = int(m.group(1))
        if plan not in WINDOWS:
            bad.append("#9 窗口水平 %d 不在协议登记的 %s 里" % (plan, list(WINDOWS)))
        if arm != "ks":
            bad.append("#9 S 前缀轮必须是 KS 臂，实际 %s" % arm)
        got = meta.get("window_seconds")
        if got is None:
            bad.append("#9 meta 缺 window_seconds（采集时未传 --window）")
        elif got != str(plan):
            bad.append("#9 meta.window_seconds=%s 与 run_id 计划 %d 不符" % (got, plan))
        return "S%d" % plan, plan
    if ANCHOR_RE.match(run_id):
        if arm != "hpa":
            bad.append("#9 A 前缀轮必须是 HPA 臂，实际 %s" % arm)
        if "window_seconds" in meta:
            bad.append("#9 HPA 锚点不该带 window_seconds（HPA 无此字段）")
        return "ANCHOR", None
    bad.append("#9 run_id %r 不符合协议命名 S{w}-{n} / A{n}" % run_id)
    return "UNKNOWN", None


def analyze_one(prefix):
    """读一轮，返回描述 dict；文件不齐返回 None。"""
    csv_p, meta_p = prefix + ".csv", prefix + ".meta.txt"
    fail_p = prefix + ".failures.jsonl"
    if not os.path.exists(csv_p) or not os.path.exists(meta_p):
        return None
    rows = A.load_long(csv_p)
    if not rows:
        return None
    meta = A.load_meta(meta_p)
    run_id = meta.get("run_id", os.path.basename(prefix).replace("run-", "", 1))
    arm = meta.get("arm", rows[0]["arm"])
    bad = list(A.invalidations(rows))

    # 轮末累计 fail（协议 §5.1 登记项），只用来判事件流是否残缺。
    total_fail = 0
    for key, val in meta.items():
        if key.startswith("loadgen_loadgen-") and "fail=" in val:
            try:
                total_fail += int(val.split("fail=", 1)[1].split()[0])
            except (ValueError, IndexError):
                pass
    events = int(meta.get("failures_events", "0") or 0)
    if not os.path.exists(fail_p):
        bad.append("#7 缺 failures.jsonl")
    elif events < 0.8 * total_fail:
        # 协议 §7 规则 7 只说「少于累计 fail 的 80%」。累计 fail=0 且事件=0
        # 是一轮零失败的合法结果，不是日志被裁；total_fail>0 时 events=0
        # 仍由 0 < 0.8*total_fail 抓到。2026-12-06 采集中修正：原实现多加了
        # events==0 条件，把零失败轮误判成残缺（A2 锚点触发）。
        bad.append("#7 事件流残缺（events=%d / 累计 fail=%d）" % (events, total_fail))

    if meta.get("demoapp_image") != EXPECTED_IMAGE:
        bad.append("#8 demoapp_image=%r 不是 %s" % (meta.get("demoapp_image"), EXPECTED_IMAGE))
    if meta.get("telemetry") != "1":
        bad.append("#8 telemetry=%r（应为 1）" % meta.get("telemetry"))

    group, plan = planned_window(run_id, meta, arm, bad)
    s = F.scope(prefix)
    m = A.metrics_table(rows)
    return {
        "run_id": run_id, "arm": arm, "group": group, "plan": plan,
        "valid": not bad, "bad": bad,
        "cost": m["副本-分钟（成本代理）"],
        "inside": s["inside"] if s else None,
        "pre": s["pre"] if s else None,
        "total_fail": total_fail,
        "tail": rows[-1]["replicas"],
        "scaleup": m["扩容响应（突发#1，秒）"],
        "peak": m["峰值副本数"],
        "mis": m["误缩容次数（突发#2）"],
    }


def spread(vals):
    return max(vals) - min(vals) if len(vals) > 1 else 0.0


def protocol_complete(stats):
    """5 个水平各有 ROUNDS_BASE 个 VALID 轮才算跑完协议。

    没跑完不许比对判定线：d2a-protocol §10 写了「未完成的协议不从中提取
    任何方向性结论」，半份曲线给出的「无可测影响」是假结论。
    """
    return all(stats["S%d" % w]["n"] >= ROUNDS_BASE for w in WINDOWS)


def group_stats(runs, group):
    ok = [r for r in runs if r["valid"] and r["group"] == group]
    costs = [r["cost"] for r in ok]
    ins = [r["inside"] for r in ok if r["inside"] is not None]
    n = len(ok)
    cv = None
    if len(ins) > 1 and statistics.mean(ins) > 0:
        cv = statistics.stdev(ins) / statistics.mean(ins)
    if n < ROUNDS_BASE:
        advice = "补到 %d 轮" % ROUNDS_BASE
    elif cv is not None and cv > CV_SUPPLEMENT and n < ROUNDS_MAX:
        advice = "CV %.3f > %.2f，补到 %d 轮" % (cv, CV_SUPPLEMENT, ROUNDS_MAX)
    else:
        advice = "无需补轮"
    return {
        "n": n, "window": group[1:] if group.startswith("S") else group,
        "cost_mean": statistics.mean(costs) if costs else None,
        "cost_spread": spread(costs),
        "inside_mean": statistics.mean(ins) if ins else None,
        "inside_spread": spread(ins),
        "cv": cv, "advice": advice,
    }


def report(runs):
    lines = []
    lines.append("## 每轮（判废 9 条，机器判，人不能推翻）\n")
    lines.append("| run | arm | 窗口(s) | 判定 | 副本-分钟 | 窗口内失败 | 预热期失败 | "
                 "尾态副本 | 扩容响应(s) | 峰值 | 误缩容 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in runs:
        verdict = "VALID" if r["valid"] else "INVALID: " + "；".join(r["bad"])
        lines.append("| %s | %s | %s | %s | %.1f | %s | %s | %d | %s | %d | %d |"
                     % (r["run_id"], r["arm"], r["plan"] if r["plan"] is not None else "n/a",
                        verdict, r["cost"],
                        r["inside"] if r["inside"] is not None else "n/a",
                        r["pre"] if r["pre"] is not None else "n/a",
                        r["tail"], r["scaleup"] if r["scaleup"] is not None else "n/a",
                        r["peak"], r["mis"]))
    lines.append("")

    lines.append("## 按窗口水平汇总（只算 VALID 轮）\n")
    lines.append("| 窗口(s) | n | 副本-分钟 均值 | 极差 | 窗口内失败 均值 | 极差 | CV | 补轮建议 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    stats = {}
    for w in WINDOWS:
        g = "S%d" % w
        st = group_stats(runs, g)
        stats[g] = st
        fmtv = lambda v: "%.2f" % v if v is not None else "n/a"
        lines.append("| %d | %d | %s | %.2f | %s | %d | %s | %s |"
                     % (w, st["n"], fmtv(st["cost_mean"]), st["cost_spread"],
                        fmtv(st["inside_mean"]), st["inside_spread"],
                        "%.3f" % st["cv"] if st["cv"] is not None else "n/a",
                        st["advice"]))
    anchors = [r for r in runs if r["valid"] and r["group"] == "ANCHOR"]
    if anchors:
        c = [r["cost"] for r in anchors]
        i = [r["inside"] for r in anchors if r["inside"] is not None]
        lines.append("| HPA 锚点 | %d | %.2f | %.2f | %s | %.2f | %s | 同批参照，不进判定线 |"
                     % (len(anchors), statistics.mean(c), spread(c),
                        "%.2f" % statistics.mean(i) if i else "n/a", spread(i) if i else 0.0,
                        "n/a"))
    lines.append("")

    lines.append("## 成本对稳定性的前沿（只描述，不判最优）\n")
    lines.append("| 窗口(s) | 副本-分钟 均值 | 窗口内失败 均值 |")
    lines.append("|---|---|---|")
    for w in WINDOWS:
        st = stats["S%d" % w]
        lines.append("| %d | %s | %s |"
                     % (w, "%.2f" % st["cost_mean"] if st["cost_mean"] is not None else "n/a",
                        "%.2f" % st["inside_mean"] if st["inside_mean"] is not None else "n/a"))
    lines.append("")

    lines.append("## 判定线机械比对（阈值先于数据，协议 §4）\n")
    if not protocol_complete(stats):
        lines.append("协议未完成，不比对判定线。5 个水平各需 %d 个 VALID 轮，"
                     "当前有效轮数：%s。" % (ROUNDS_BASE,
                                          " / ".join("%ds=%d" % (w, stats["S%d" % w]["n"])
                                                     for w in WINDOWS)))
        lines.append("d2a-protocol §10：未完成的协议不从中提取任何方向性结论。"
                     "半份曲线算出来的极差不作数。")
        return lines

    costs = [st["cost_mean"] for st in stats.values() if st["cost_mean"] is not None]
    fails = [st["inside_mean"] for st in stats.values() if st["inside_mean"] is not None]
    cs, fs = spread(costs), spread(fails)
    lines.append("- 副本-分钟跨水平均值极差 %.2f，阈值 %.1f：%s"
                 % (cs, COST_SPREAD_MIN, "有可测影响" if cs >= COST_SPREAD_MIN else "无可测影响"))
    lines.append("- 窗口内失败数跨水平均值极差 %.2f，阈值 %d：%s"
                 % (fs, FAIL_SPREAD_MIN, "有可测影响" if fs >= FAIL_SPREAD_MIN else "无可测影响"))
    lines.append("- 两者都无可测影响时，结果文档按协议 §4 写「默认 60s 缺乏本场景的实证支持，"
                 "维持现状并标注为未校准」。")
    lines.append("- 曲线不单调就如实报告，不平滑、不插值、不挑好看的水平。"
                 "本节只做机械比对，不做检验，不补 p 值。")
    return lines


def analyze_dir(runs_dir):
    runs_dir = Path(runs_dir)
    prefixes = sorted(
        str(p)[:-len(".meta.txt")] for p in runs_dir.glob("run-*.meta.txt")
    )
    runs = [r for r in (analyze_one(p) for p in prefixes) if r is not None]
    if not runs:
        sys.exit("%s 里没有可分析的 run-*.csv + .meta.txt" % runs_dir)
    return runs, report(runs)


def _synth(prefix, run_id, arm, window, *, events=3, fail_total=3,
           bad_window=None, missing_events=False):
    """造一轮能通过 §6 六条判废的最小数据，供 selftest 用。"""
    base = datetime(2026, 12, 5, tzinfo=timezone.utc)

    def rfc(sec):
        return (base + timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    with open(prefix + ".csv", "w", encoding="utf-8") as f:
        f.write("run_id,arm,ts,phase,replicas,desired,cpu_m,qps\n")
        for t in range(0, 1141, 5):
            if t < 120:
                rep, qps, phase = 1, 12, "baseline"
            elif t < 360:
                rep, qps, phase = min(5, 1 + (t - 120) // 60), 150, "burst1"
            elif t < 480:
                rep, qps, phase = 5, 0, "idle1"
            elif t < 600:
                rep, qps, phase = 5, 150, "burst2"
            else:
                rep, qps, phase = max(1, 5 - (t - 600) // 120), 0, "idle2"
            f.write("%s,%s,%d,%s,%d,%d,%d,%d\n"
                    % (run_id, arm, t, phase, rep, rep, 100, qps))

    with open(prefix + ".meta.txt", "w", encoding="utf-8") as f:
        f.write("run_id=%s\narm=%s\npair=1\ntelemetry=1\n" % (run_id, arm))
        f.write("demoapp_image=%s\n" % EXPECTED_IMAGE)
        f.write("started_at=%s\nduration=1140\nfinished_at=%s\n"
                % (rfc(0), rfc(1200)))
        if window is not None and window != "":
            f.write("window_seconds=%s\n" % (bad_window if bad_window is not None else window))
        f.write("failures_events=%d\n" % (0 if missing_events else events))
        f.write("loadgen_loadgen-steady-%s=loadgen stats: ok=100 fail=%d\n"
                % (arm, fail_total))

    if not missing_events and events > 0:
        with open(prefix + ".failures.jsonl", "w", encoding="utf-8") as f:
            for t, kind in ((-5, "connection_refused"), (-2, "connection_refused"),
                            (100, "timeout")):
                f.write(json.dumps({"ts": rfc(t), "kind": kind, "status": 0}) + "\n")
    else:
        open(prefix + ".failures.jsonl", "w", encoding="utf-8").close()
    open(prefix + ".pod-events.json", "w", encoding="utf-8").write("{}")


def selftest():
    with tempfile.TemporaryDirectory() as d:
        # S0 两轮 VALID，S60 一轮 VALID 一轮窗口不符，S30 一轮事件流残缺，
        # A1 锚点，A2 零失败锚点（累计 fail=0 / events=0 合法，2026-12-06 修正 #7）
        _synth(os.path.join(d, "run-S0-1"), "S0-1", "ks", 0)
        _synth(os.path.join(d, "run-S0-2"), "S0-2", "ks", 0)
        _synth(os.path.join(d, "run-S60-1"), "S60-1", "ks", 60, bad_window=30)
        _synth(os.path.join(d, "run-S60-2"), "S60-2", "ks", 60)
        _synth(os.path.join(d, "run-S30-1"), "S30-1", "ks", 30, missing_events=True)
        _synth(os.path.join(d, "run-A1"), "A1", "hpa", None)
        _synth(os.path.join(d, "run-A2"), "A2", "hpa", None, events=0, fail_total=0)

        runs, lines = analyze_dir(d)
        out = "\n".join(lines)
        assert len(runs) == 7, "应有 7 轮，实际 %d" % len(runs)
        by_id = {r["run_id"]: r for r in runs}
        assert by_id["S0-1"]["valid"] and by_id["S0-2"]["valid"], "S0 两轮应 VALID"
        assert by_id["S60-2"]["valid"] and by_id["A1"]["valid"], "S60-2 / A1 应 VALID"
        assert by_id["A2"]["valid"], "零失败轮（累计 fail=0 / events=0）不应触发 #7"
        assert not by_id["S60-1"]["valid"] and any("#9" in b for b in by_id["S60-1"]["bad"]), \
            "窗口值与 run_id 不符应触发 #9"
        assert not by_id["S30-1"]["valid"] and any("#7" in b for b in by_id["S30-1"]["bad"]), \
            "事件流残缺应触发 #7"
        assert by_id["S0-1"]["inside"] == 1 and by_id["S0-1"]["pre"] == 2, \
            "统计段切分错误：%r" % (by_id["S0-1"],)
        assert "| 0 | 2 |" in out and "| HPA 锚点 | 2 |" in out, "分组汇总行缺失"
        assert "成本对稳定性的前沿" in out and "判定线机械比对" in out, "前沿或判定线段缺失"
        assert "协议未完成，不比对判定线" in out, "半份数据不许给出极差结论"
        assert "补到 3 轮" in out, "S60 / S30 应给出补轮建议"
        s = group_stats(runs, "S0")
        assert s["n"] == 2 and s["cost_mean"] is not None, "S0 汇总错误"
        # 完整协议的分支也测一次：直接造 5 个水平各 3 轮的 stats
        full = {"S%d" % w: {"n": ROUNDS_BASE, "cost_mean": 70.0 + w / 100,
                            "cost_spread": 0.0, "inside_mean": 100.0 + w,
                            "inside_spread": 0.0, "cv": 0.1, "advice": "无需补轮"}
                for w in WINDOWS}
        assert protocol_complete(full), "5 水平各 3 轮应判定为协议完成"
        full["S300"]["n"] = 2
        assert not protocol_complete(full), "任一水平不足 3 轮应是协议未完成"
        print(out)
        print("selftest OK: 9 条判废 / 窗口分组 / 统计段 / 前沿表 / "
              "协议完成度闸门 / 判定线阈值 / 补轮建议 均通过")
        return 0


def main():
    ap = argparse.ArgumentParser(description="稳定窗口扫描：分组描述统计（不做检验）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dir", help="轮次目录，如 docs/benchmark/stabilization-sweep")
    g.add_argument("--selftest", action="store_true", help="合成数据自测，CI 跑这个")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    runs, lines = analyze_dir(args.dir)
    print("\n".join(lines))
    print()
    print("扫描统计完成：%d 轮，VALID %d，INVALID %d（只描述、不做检验）"
          % (len(runs), sum(1 for r in runs if r["valid"]),
             sum(1 for r in runs if not r["valid"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
