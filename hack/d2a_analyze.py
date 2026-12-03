#!/usr/bin/env python
"""D2a 分析：长表指标 + 机器判废 + 配对符号检验（d2a-protocol.md §2/§4/§6）。

两种模式：

  适配层模式（§5.3 验收的对象之一，独立于 benchmark_report.py 重新实现）：
      python hack/d2a_analyze.py --wide docs/benchmark/data.csv
    读 v1 宽表（ts,phase,hpa_desired,hpa_current,...），转成长表行后走同一套
    指标函数，输出与 v1 相同的 8 项指标 + 吞吐/CPU 对照。与
    hack/benchmark_report.py 的逐项一致性由 hack/d2a_acceptance.py 断言。

  聚合模式（跑完 D2a 轮之后）：
      python hack/d2a_analyze.py --runs docs/benchmark/d2a
    读 run-NN.csv（§5.1 长表：run_id,arm,ts,phase,replicas,desired,cpu_m,qps）
    与 run-NN.meta.txt（arm/pair/git_commit/controller_image_id/loadgen 失败数），
    输出：每轮指标、§6 六条判废结论、配对差 d_i、§4 符号检验与描述统计。

  失败请求描述模式（协议 §5.1 登记的轮末 failures，只描述不检验）：
      python hack/d2a_analyze.py --failures docs/benchmark/d2a
    输出每轮稳态失败数、副本变更/缩容次数/尾态副本、分臂描述统计与 KS 分档。
    不做检验、不进 §3 配对符号检验、不升格为主结论（§5.4）；meta 里没有失败
    时间戳与错误类型，机理留空，不猜。

判定线不在本文件里：§4 的判定写在协议里，本脚本只报告 k/5 与对应措辞，
不新增检验、不做变量转换、不做剔除（§5.4）。删轮的权力只属于判废规则。
"""

import csv
import math
import sys
from pathlib import Path

BURST1 = (120, 360)
BURST2 = (480, 600)
IDLE2_START = 600

# ---------------- 长表指标（§2） ----------------
# 长表行: dict(run_id, arm, ts, phase, replicas, desired, cpu_m, qps)
# 算法逐条对齐 benchmark_report.py（阶梯积分口径等），实现独立，验收脚本比对。


def _series(rows, key):
    return [(r["ts"], r[key]) for r in rows]


def first_above(rows, key, threshold, after):
    for r in rows:
        if r["ts"] >= after and r[key] > threshold:
            return r["ts"] - after
    return None


def value_near(rows, key, t):
    best = min(rows, key=lambda r: abs(r["ts"] - t))
    return best[key]


def peak(rows, key):
    return max(r[key] for r in rows)


def time_at_peak(rows, key, after):
    p = peak(rows, key)
    for r in rows:
        if r["ts"] >= after and r[key] == p:
            return r["ts"] - after
    return None


def back_to_peak(rows, key, after):
    p = peak(rows, key)
    start = value_near(rows, key, after)
    if start >= p:
        return "0（未缩容）"
    for r in rows:
        if r["ts"] >= after and r[key] >= p:
            return f"{r['ts'] - after}s"
    return "未回到峰值"


def changes(rows, key):
    n = 0
    prev = None
    for _, v in _series(rows, key):
        if prev is not None and v != prev:
            n += 1
        prev = v
    return n


def replica_seconds(rows, key):
    total = 0
    prev_ts = prev_v = None
    for r in rows:
        if prev_ts is not None:
            total += prev_v * (r["ts"] - prev_ts)
        prev_ts, prev_v = r["ts"], r[key]
    return total / 60.0


def recovery(rows, key, after):
    for r in rows:
        if r["ts"] >= after and r[key] <= 1:
            return r["ts"] - after
    return None


def misclassification_count(rows):
    """误缩容（§2 计数指标）：突发#2 窗口 [480,600] 内 replicas 相邻采样出现
    下降计 1 次，连续多步各计 1 次。HPA 侧预期恒 0。"""
    n = 0
    prev = None
    for r in rows:
        if BURST2[0] <= r["ts"] <= BURST2[1] + 5:
            if prev is not None and r["replicas"] < prev:
                n += 1
            prev = r["replicas"]
    return n


def metrics_table(rows):
    """8 项指标（v1 同口径）+ 突发#1 窗口的吞吐/CPU 均值，返回 dict。"""
    return {
        "扩容响应（突发#1，秒）": first_above(rows, "replicas", 1, BURST1[0]),
        "峰值副本数": peak(rows, "replicas"),
        "到达峰值用时（突发#1，秒）": time_at_peak(rows, "replicas", BURST1[0]),
        "空闲#1 结束时副本数": value_near(rows, "replicas", BURST1[1] + 120),
        "突发#2 回到峰值用时": back_to_peak(rows, "replicas", BURST2[0]),
        "副本变更次数（全程）": changes(rows, "replicas"),
        "副本-分钟（成本代理）": replica_seconds(rows, "replicas"),
        "空闲后回到 1 副本（秒）": recovery(rows, "replicas", IDLE2_START),
        "误缩容次数（突发#2）": misclassification_count(rows),
    }


def burst1_qps_cpu(rows):
    win = [r for r in rows if BURST1[0] + 60 <= r["ts"] <= BURST1[1]]
    if not win:
        return None
    qps = sum(r["qps"] for r in win) / len(win)
    cpu = sum(r["cpu_m"] for r in win) / len(win)
    return qps, cpu


# ---------------- 机器判废（§6，人不能推翻） ----------------


def invalidations(rows):
    """返回触发的判废规则列表。每条对应历史上一轮真实废掉的原因。"""
    bad = []
    ts = [r["ts"] for r in rows]
    intervals = [b - a for a, b in zip(ts, ts[1:])]

    # 1. 时间轴拉伸（run2 前的循环计数器 bug）
    if intervals:
        srt = sorted(intervals)
        med = srt[len(srt) // 2]
        frac = sum(1 for i in intervals if i > 10) / len(intervals)
        if med > 7 or frac > 0.10:
            bad.append(f"#1 时间轴拉伸（中位间隔 {med}s，>10s 占比 {frac:.0%}）")

    # 2. 突发窗口内 QPS 连续 > 60s 为 0（run3 信号失明）
    for name, (lo, hi) in (("突发#1", BURST1), ("突发#2", BURST2)):
        zeros = [r["ts"] for r in rows if lo <= r["ts"] <= hi and r["qps"] <= 0.0]
        # 连续段：排序后相邻差 <= 10s（约两个采样周期）视为同一段
        span = 0
        if zeros:
            run_start = prev = zeros[0]
            best = 0
            for t in zeros[1:]:
                if t - prev <= 10:
                    prev = t
                else:
                    best = max(best, prev - run_start)
                    run_start = prev = t
            best = max(best, prev - run_start)
            span = best
        if span > 60:
            bad.append(f"#2 {name} QPS 连续为 0 跨度 {span}s（信号失明）")

    # 3. 突发窗口内副本峰值 < 5（run2 超卖失明）
    for name, (lo, hi) in (("突发#1", BURST1), ("突发#2", BURST2)):
        p = max((r["replicas"] for r in rows if lo <= r["ts"] <= hi), default=0)
        if p < 5:
            bad.append(f"#3 {name} 副本峰值 {p} < 5（超卖失明）")

    # 4. t < 120 时副本数 > 1（上一轮没清干净，基线污染）
    early = [r for r in rows if r["ts"] < 120 and r["replicas"] > 1]
    if early:
        bad.append(f"#4 基线期副本数 >1（{len(early)} 个采样）")

    # 5. QPS 首次超过 100 距突发起点 > 60s（loadgen 启动异常，串行+保底 CPU 后不应出现）
    for name, lo in (("突发#1", BURST1[0]), ("突发#2", BURST2[0])):
        lag = first_above(rows, "qps", 100, lo)
        if lag is None:
            bad.append(f"#5 {name} QPS 从未超过 100")
        elif lag > 60:
            bad.append(f"#5 {name} QPS 首破 100 用时 {lag}s > 60s")

    # 6. 采集设施不可用（run3 Prometheus CrashLoop；用全程恒 0 作代理）
    if rows and all(r["qps"] <= 0.0 for r in rows):
        bad.append("#6 全程 QPS 为 0（Prometheus 不可用）")
    if rows and all(r["cpu_m"] == 0 for r in rows):
        bad.append("#6 全程 CPU 采样为 0（metrics-server 不可用）")

    return bad


# ---------------- 输入 ----------------


def load_long(path):
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append({
                "run_id": r["run_id"],
                "arm": r["arm"],
                "ts": int(float(r["ts"])),
                "phase": r["phase"],
                "replicas": int(float(r["replicas"])),
                "desired": int(float(r["desired"])),
                "cpu_m": int(float(r["cpu_m"])),
                "qps": float(r["qps"]),
            })
    return rows


def load_meta(path):
    meta = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if "=" in line:
                k, v = line.split("=", 1)
                meta[k.strip()] = v.strip()
    return meta


def wide_to_long(path):
    """§5.3 适配层：v1 宽表 → 两臂长表行。这是长表指标函数对历史数据的兼容。

    QPS 按 v1 的口径取 int(float(v))：benchmark_report.py 的 loader 对所有数值列
    都这么截断，适配层要复刻同一消费语义，验收才逐项一致（首次跑就抓到
    158.8 → 159 vs 158 的这类差异，这就是这条验收存在的意义）。
    """
    with open(path, newline="", encoding="utf-8") as f:
        wide = list(csv.DictReader(f))
    out = {"HPA（CPU 50%）": [], "KubeStasis（QPS 16/Pod）": []}
    for r in wide:
        ts = int(float(r["ts"]))
        out["HPA（CPU 50%）"].append({
            "run_id": "v1", "arm": "hpa", "ts": ts, "phase": r["phase"],
            "replicas": int(float(r["hpa_current"])), "desired": int(float(r["hpa_desired"])),
            "cpu_m": int(float(r["hpa_cpu_m"])), "qps": int(float(r["hpa_qps"])),
        })
        out["KubeStasis（QPS 16/Pod）"].append({
            "run_id": "v1", "arm": "ks", "ts": ts, "phase": r["phase"],
            "replicas": int(float(r["ks_ready"])), "desired": int(float(r["ks_spec"])),
            "cpu_m": int(float(r["ks_cpu_m"])), "qps": int(float(r["ks_qps"])),
        })
    return out


# ---------------- 模式一：适配层（--wide） ----------------


def fmt(v, unit=""):
    return "—" if v is None else f"{v}{unit}"


def run_wide(path):
    sides = wide_to_long(path)
    rows0 = list(sides.values())[0]
    print(f"# 采样：{sum(len(v) for v in sides.values()) // 2} 行，{rows0[0]['ts']}s → {rows0[-1]['ts']}s\n")
    print("| 指标 | " + " | ".join(sides) + " |")
    print("|---|" + "---|" * len(sides))
    units = {
        "扩容响应（突发#1，秒）": "s",
        "空闲后回到 1 副本（秒）": "s",
    }
    keys = [
        "扩容响应（突发#1，秒）", "峰值副本数", "到达峰值用时（突发#1，秒）",
        "空闲#1 结束时副本数", "突发#2 回到峰值用时", "副本变更次数（全程）",
        "副本-分钟（成本代理）", "空闲后回到 1 副本（秒）",
    ]
    for label in keys:
        vals = []
        for rows in sides.values():
            m = metrics_table(rows)
            v = m[label]
            if label == "副本-分钟（成本代理）":
                vals.append(f"{v:.1f}")
            elif label in ("到达峰值用时（突发#1，秒）",):
                vals.append(fmt(v, "s"))
            else:
                vals.append(fmt(v, units.get(label, "")))
        print(f"| {label} | " + " | ".join(vals) + " |")
    print("\n## 吞吐与 CPU 对照（突发窗口均值）\n")
    print("| 组 | 平均 QPS | 平均 CPU(m) | 每千 QPS 的 CPU 核数 |")
    print("|---|---|---|---|")
    # 组名用 v1 的短名（HPA / KubeStasis），适配层验收逐字符比对
    short = {"HPA（CPU 50%）": "HPA", "KubeStasis（QPS 16/Pod）": "KubeStasis"}
    for label, rows in sides.items():
        r = burst1_qps_cpu(rows)
        if not r:
            continue
        qps, cpu = r
        cores = (cpu / 1000.0) / (qps / 1000.0) if qps else 0
        print(f"| {short[label]} | {qps:.0f} | {cpu:.0f} | {cores:.1f} |")


# ---------------- 模式二：聚合（--runs） ----------------


def run_aggregate(runs_dir):
    runs_dir = Path(runs_dir)
    runs = []
    for csv_path in sorted(runs_dir.glob("run-*.csv")):
        meta_path = csv_path.with_suffix(".meta.txt")
        rows = load_long(csv_path)
        if not rows:
            continue
        meta = load_meta(meta_path) if meta_path.exists() else {}
        runs.append({"csv": csv_path.name, "rows": rows, "meta": meta})

    if not runs:
        sys.exit(f"{runs_dir} 里没有 run-*.csv")

    # ---- 每轮指标与判废 ----
    print("## 每轮指标与判废（§6 机器判，人不能推翻）\n")
    print("| run | arm | pair | 判定 | 副本-分钟 | 扩容响应(s) | 峰值 | 误缩容 | 失败数 |")
    print("|---|---|---|---|---|---|---|---|---|")
    verdict = {}
    for rn in runs:
        rows = rn["rows"]
        m = metrics_table(rows)
        bad = invalidations(rows)
        verdict[rn["csv"]] = (not bad, bad)
        arm = rn["meta"].get("arm", rows[0]["arm"])
        pair = rn["meta"].get("pair", "?")
        fails = ""
        for k, v in rn["meta"].items():
            if k.startswith("loadgen_loadgen-") and "fail" in v.lower():
                fails = v
        print(f"| {rn['csv']} | {arm} | {pair} | {'VALID' if not bad else 'INVALID: ' + '；'.join(bad)} "
              f"| {m['副本-分钟（成本代理）']:.1f} | {fmt(m['扩容响应（突发#1，秒）'])} "
              f"| {m['峰值副本数']} | {m['误缩容次数（突发#2）']} | {fails} |")

    # ---- 配对（协议 §3 ABBA；备用轮 meta 里 pair 相同、时间更晚的 VALID 优先） ----
    pairs = {}
    for rn in runs:
        pair = rn["meta"].get("pair")
        if not pair:
            continue
        arm = rn["meta"].get("arm", rows[0]["arm"])
        ok, _ = verdict[rn["csv"]]
        # 同一配对同臂多轮（原轮 + 备用）时取时间上最新的 VALID 轮
        key = (pair, arm)
        prev = pairs.get(key)
        if prev is None or (ok and (not prev[1] or rn["csv"] > prev[0])):
            pairs[key] = (rn["csv"], ok)

    print("\n## 配对差（d = 副本-分钟_KS − 副本-分钟_HPA，§3）\n")
    print("| 配对 | HPA 轮 | KS 轮 | d_i |")
    print("|---|---|---|---|")
    pair_ids = sorted({p for p, _ in pairs})
    ds = []
    per_arm_rm = {"hpa": [], "ks": []}
    for p in pair_ids:
        hpa = pairs.get((p, "hpa"))
        ks = pairs.get((p, "ks"))
        if not (hpa and hpa[1] and ks and ks[1]):
            print(f"| {p} | {hpa[0] if hpa else '—'}{'' if hpa and hpa[1] else '（INVALID）'} "
                  f"| {ks[0] if ks else '—'}{'' if ks and ks[1] else '（INVALID）'} | — |")
            continue
        hpa_rows = load_long(runs_dir / hpa[0])
        ks_rows = load_long(runs_dir / ks[0])
        rm_h = replica_seconds(hpa_rows, "replicas")
        rm_k = replica_seconds(ks_rows, "replicas")
        d = rm_k - rm_h
        ds.append(d)
        per_arm_rm["hpa"].append(rm_h)
        per_arm_rm["ks"].append(rm_k)
        print(f"| {p} | {hpa[0]} | {ks[0]} | {d:+.1f} |")

    # ---- 符号检验（§4，判定线已在协议里写死） ----
    print("\n## 符号检验（§4）\n")
    n = len(ds)
    if n == 0:
        print("没有可用的完整配对。")
        return
    k = sum(1 for d in ds if d < 0)
    p = sum(math.comb(n, i) for i in range(k, n + 1)) / 2 ** n
    if n == 5 and k == 5:
        verdict_line = "支持 H1（p = 0.031）：在本协议口径内，副本-分钟差异经 5 次独立配对重复确证"
    elif n == 5 and k == 4:
        verdict_line = "方向一致、证据不足（p = 0.188）——不许用「确认」「证明」"
    else:
        verdict_line = "未检出副本-分钟差异；不等于证明无差异"
    print(f"k = {k}/{n} 个 d_i < 0（单侧精确 p = {p:.3f}）\n")
    print(f"判定：{verdict_line}")
    if n < 5:
        print(f"（完整配对 {n} < 5：按 §10 降级为不判定，只发描述统计）")

    # ---- 描述统计（§2：只描述，不做检验） ----
    mean_d = sum(ds) / len(ds)
    print(f"\n配对差均值 {mean_d:+.1f}；每臂 σ（n={n}，仅描述）：", end="")
    for arm in ("hpa", "ks"):
        v = per_arm_rm[arm]
        if len(v) > 1:
            mu = sum(v) / len(v)
            sd = math.sqrt(sum((x - mu) ** 2 for x in v) / (len(v) - 1))
            print(f" {arm}={sd:.1f}", end="")
    print()


def run_failures(runs_dir):
    """协议 §5.1 登记的轮末 failures，只做描述统计。

    判废沿用 invalidations，不另写一套规则；INVALID 轮单列但不进汇总。
    这里没有失败时间戳和错误类型，Pod 终止时间对不上，所以只报数与方向，
    不给机理。想查机理得补采集，那是另一轮实验的事。
    """
    runs_dir = Path(runs_dir)
    runs = []
    for csv_path in sorted(runs_dir.glob("run-*.csv")):
        meta_path = csv_path.with_suffix(".meta.txt")
        rows = load_long(csv_path)
        if not rows:
            continue
        meta = load_meta(meta_path) if meta_path.exists() else {}
        fails = 0
        for key, val in meta.items():
            if key.startswith("loadgen_loadgen-") and "fail=" in val:
                fails += int(val.split("fail=", 1)[1].split()[0])
        reps = [r["replicas"] for r in rows]
        runs.append({
            "name": csv_path.stem,
            "arm": meta.get("arm", rows[0]["arm"]),
            "pair": meta.get("pair", "?"),
            "valid": not invalidations(rows),
            "fail": fails,
            "changes": sum(1 for a, b in zip(reps, reps[1:]) if a != b),
            "downs": sum(1 for a, b in zip(reps, reps[1:]) if b < a),
            "tail": reps[-1],
            "peak": max(reps),
        })

    if not runs:
        sys.exit(f"{runs_dir} 里没有 run-*.csv")

    def median(vals):
        s = sorted(vals)
        n = len(s)
        return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2

    def desc(vals):
        return (f"均值 {sum(vals) / len(vals):.1f} / 中位 {median(vals):g} "
                f"/ 极差 {min(vals)}–{max(vals)}")

    print("## 每轮（判定沿用 §6 机器判废，INVALID 轮不进汇总）\n")
    print("| run | 臂 | 配对 | 判定 | 稳态失败数 | 副本变更 | 缩容次数 | 尾态副本 | 峰值 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r in runs:
        print(f"| {r['name']} | {r['arm']} | {r['pair']} | "
              f"{'VALID' if r['valid'] else 'INVALID'} | {r['fail']} | {r['changes']} | "
              f"{r['downs']} | {r['tail']} | {r['peak']} |")

    by_arm = {}
    for r in runs:
        if r["valid"]:
            by_arm.setdefault(r["arm"], []).append(r)
    print("\n## 分臂汇总（仅 VALID）\n")
    print("| 臂 | n | 失败数 | 副本变更 | 缩容次数 | 尾态副本 |")
    print("|---|---|---|---|---|---|")
    for arm in ("hpa", "ks"):
        g = by_arm.get(arm, [])
        if not g:
            continue
        print(f"| {arm} | {len(g)} | {desc([r['fail'] for r in g])} | "
              f"{desc([r['changes'] for r in g])} | "
              f"{desc([r['downs'] for r in g])} | "
              f"{desc([r['tail'] for r in g])} |")

    h = [r["fail"] for r in by_arm.get("hpa", [])]
    k = [r["fail"] for r in by_arm.get("ks", [])]
    if h and k:
        print(f"\nKS 均值 / HPA 均值 = {(sum(k) / len(k)) / (sum(h) / len(h)):.1f}；"
              f"中位比 = {median(k) / median(h):.0f}")

    print("\nKS 侧按失败数排序（看分档）：")
    for r in sorted(by_arm.get("ks", []), key=lambda x: x["fail"]):
        print(f"  {r['name']}: {r['fail']} 次失败，{r['changes']} 次变更 / {r['downs']} 次缩容")


def main():
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "--wide":
        run_wide(args[1])
    elif len(args) == 2 and args[0] == "--runs":
        run_aggregate(args[1])
    elif len(args) == 2 and args[0] == "--failures":
        run_failures(args[1])
    else:
        sys.exit("用法: python hack/d2a_analyze.py --wide data.csv | --runs DIR | --failures DIR")


if __name__ == "__main__":
    main()
