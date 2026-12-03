#!/usr/bin/env python
"""D2a 适配层验收（d2a-protocol.md §5.3，方案 B）。

断言：新分析脚本（hack/d2a_analyze.py --wide，长表路径）对 v1 宽表
docs/benchmark/data.csv 重算的 8 项指标 + 吞吐/CPU 对照，与现版
hack/benchmark_report.py 的输出**逐项一致**。

这是「丢旧脚本不伤可复算承诺」的验收线——先过这条，再跑任何 D2a 轮。
跑法：python hack/d2a_acceptance.py（无参数；两个被验脚本以固定输入调用）。
"""

import re
import subprocess
import sys
from pathlib import Path

HACK = Path(__file__).parent
ROOT = HACK.parent
DATA = ROOT / "docs/benchmark/data.csv"


def run(cmd):
    r = subprocess.run([sys.executable, str(HACK / cmd[0]), *cmd[1:]],
                       capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        sys.exit(f"命令失败 {cmd}:\n{r.stderr}")
    return r.stdout


def parse_metric_table(text):
    """取「| 指标 | ... |」表 → {label: (arm1, arm2)}；再取吞吐表 → {组: (qps, cpu, cores)}。"""
    metrics = {}
    throughput = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if re.match(r"^\| 指标 \|", lines[i]):
            for j in range(i + 2, len(lines)):
                m = re.match(r"^\| (.+?) \| (.+?) \| (.+?) \|$", lines[j])
                if not m:
                    break
                metrics[m.group(1)] = (m.group(2), m.group(3))
            i = j
        elif re.match(r"^\| 组 \|", lines[i]):
            for j in range(i + 2, len(lines)):
                m = re.match(r"^\| (.+?) \| (.+?) \| (.+?) \| (.+?) \|$", lines[j])
                if not m:
                    break
                throughput[m.group(1)] = (m.group(2), m.group(3), m.group(4))
            i = j
        else:
            i += 1
    return metrics, throughput


def main():
    if not DATA.exists():
        sys.exit(f"缺输入：{DATA}")
    old_out = run(["benchmark_report.py", str(DATA)])
    new_out = run(["d2a_analyze.py", "--wide", str(DATA)])

    old_m, old_t = parse_metric_table(old_out)
    new_m, new_t = parse_metric_table(new_out)

    failures = []
    for label, vals in old_m.items():
        if label not in new_m:
            failures.append(f"新脚本缺指标行：{label}")
            continue
        for side_old, side_new, arm in zip(vals, new_m[label], ("臂1", "臂2")):
            if side_old != side_new:
                failures.append(f"[{label}][{arm}] 旧={side_old} 新={side_new}")
    for label in new_m:
        if label not in old_m:
            failures.append(f"新脚本多出指标行：{label}")

    for group, vals in old_t.items():
        if group not in new_t:
            failures.append(f"新脚本缺吞吐行：{group}")
            continue
        for a, b, col in zip(vals, new_t[group], ("QPS", "CPU", "cores")):
            if a != b:
                failures.append(f"[吞吐/{group}][{col}] 旧={a} 新={b}")

    # 采样规模也一致（长表行数 == 宽表行数 × 2 ÷ 2）
    old_n = re.search(r"# 采样：(\d+) 行，(\d+)s → (\d+)s", old_out)
    new_n = re.search(r"# 采样：(\d+) 行，(\d+)s → (\d+)s", new_out)
    if old_n and new_n and old_n.groups() != new_n.groups():
        failures.append(f"采样规模不一致：旧={old_n.groups()} 新={new_n.groups()}")

    if failures:
        print("适配层验收失败：")
        for f in failures:
            print("  -", f)
        sys.exit(1)

    n = len(old_m)
    print(f"适配层验收通过：{n} 项指标 × 2 臂 + 吞吐/CPU 对照逐项一致（输入 {DATA.name}）")


if __name__ == "__main__":
    main()
