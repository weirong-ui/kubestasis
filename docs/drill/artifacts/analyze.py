#!/usr/bin/env python3
"""演练产物只读复算：不做检验，只把轨迹按判定线口径整理出来。"""
import csv
import datetime as dt
import pathlib
import sys

OUT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "docs/drill/artifacts")


def ts(ms):
    return dt.datetime.fromtimestamp(int(ms) / 1000, dt.timezone.utc).strftime("%H:%M:%S")


def load(name):
    return list(csv.DictReader((OUT / name).open(encoding="utf-8")))


samples = load("samples.csv")
metrics = load("metrics.csv")
nodes = load("nodes.csv")
inject = [l.strip() for l in (OUT / "injections.txt").read_text(encoding="utf-8").splitlines() if l.strip()]

print("=== 时间窗 ===")
print("samples", len(samples), ts(samples[0]["ts_ms"]), "->", ts(samples[-1]["ts_ms"]))
print("metrics", len(metrics), ts(metrics[0]["ts_ms"]), "->", ts(metrics[-1]["ts_ms"]))
print("nodes  ", len(nodes), ts(nodes[0]["ts_ms"]), "->", ts(nodes[-1]["ts_ms"]))

print("\n=== 注入时刻 ===")
for l in inject:
    print(l)

print("\n=== lease holder 变化点 ===")
seq = []
for r in samples:
    h = r["holder_pod"]
    if not seq or seq[-1][1] != h:
        seq.append((ts(r["ts_ms"]), h, r["holder_exists"]))
for t, h, e in seq:
    print(t, h or "(empty)", "exists=" + e)

print("\n=== 孤儿 lease 区间（holder_exists=no）===")
spans, cur = [], None
for r in samples:
    if r["holder_exists"] == "no" and r["holder_pod"]:
        cur = cur or int(r["ts_ms"])
    elif cur is not None:
        spans.append((ts(cur), ts(r["ts_ms"]), round((int(r["ts_ms"]) - cur) / 1000)))
        cur = None
if cur is not None:
    spans.append((ts(cur), ts(samples[-1]["ts_ms"]), round((int(samples[-1]["ts_ms"]) - cur) / 1000)))
print(spans if spans else "无")

print("\n=== App 副本轨迹 ===")
reps = [(r["replicas"], r["current_replicas"], r["pods"]) for r in samples]
from collections import Counter
print("spec.replicas 分布", Counter(a for a, b, c in reps))
print("currentReplicas 分布", Counter(b for a, b, c in reps))
print("manager Pod 数分布", Counter(c for a, b, c in reps))
print("spec.replicas 峰值", max(int(a) for a, b, c in reps if a.isdigit()))
print("Phase 列（samples 无 phase，见 final-workload）")

print("\n=== 节点 Ready/NotReady 区间 ===")
for name in ("vm-0-13-ubuntu", "vm-0-2-ubuntu", "vm-0-7-ubuntu"):
    rows = [r for r in nodes if r["node"] == name]
    changes = []
    prev = None
    for r in rows:
        v = r["ready"]
        if v != prev:
            changes.append((ts(r["ts_ms"]), v))
            prev = v
    print(name, changes)

print("\n=== manager Pod 分布（nodes.csv manager_pods）===")
c = Counter(r["manager_pods"] for r in nodes)
for k, v in c.most_common(12):
    print(v, k)

print("\n=== 决策计数（按 Pod 取峰值）===")
peak_total, peak_up = {}, {}
seen = {}
for r in metrics:
    p = r["pod"]
    peak_total[p] = max(peak_total.get(p, 0), int(r["decisions_total"] or 0))
    peak_up[p] = max(peak_up.get(p, 0), int(r["scaleup_total"] or 0))
    seen.setdefault(r["ts_ms"], {})[p] = int(r["decisions_total"] or 0)
for p in peak_total:
    print(p, "decisions_peak=", peak_total[p], "scaleup_peak=", peak_up[p])
print("ScaleUp 峰值合计", sum(peak_up.values()))

print("\n=== D3：两个 Pod 同一采样区间同时增长 ===")
double = 0
prev = None
grew_rows = []
for t in sorted(seen, key=int):
    cur = seen[t]
    if prev:
        grew = [p for p in cur if p in prev and cur[p] > prev[p]]
        if len(grew) > 1:
            double += 1
            grew_rows.append((ts(t), grew))
    prev = cur
print("同时增长的区间数", double, grew_rows[:10])

print("\n=== decisions_total 变化点（每次扩容决策）===")
prev = None
for t in sorted(seen, key=int):
    cur = seen[t]
    if prev and cur != prev:
        for p in cur:
            if cur[p] != prev.get(p, 0):
                print(ts(t), p, prev.get(p, 0), "->", cur[p])
    prev = cur
