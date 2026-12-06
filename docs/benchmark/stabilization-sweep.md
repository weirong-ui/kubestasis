# 缩容稳定窗口扫描协议（2026-12-05）

> 判定线先于数据：本文在首轮采集前入库，commit 记在 §12。
> 状态：**协议已锁定，尚未采集**。本文只写判定线与口径，不写任何结果。

## 1. 为什么立项（G3 触发线的修正）

[d2a-protocol.md §9](d2a-protocol.md) 把 G3（关稳定窗口 vs 默认 60s）的立项条件
写成「D2a 的 5 个 KS 轮中误缩容 ≥ 2 次」。D2a 实测误缩容 0 次，按原规则 G3 不立项。
但同一批数据里失败请求是 KS 均值 345.0 / HPA 16.4，KS 五轮在 1140s 内都没回到
1 副本，多带 2 到 3 个尾态副本也没换到可靠性（[d2a-results.md §5](d2a-results.md)）。

触发线选错了指标。误缩容量的是「该不该缩」的正确性，失败请求量的是伸缩动作的
代价。`86ee56f` 把前者修好了，不等于后者没问题。本协议以失败请求为依据立项，
不改 D2a §9 的原文，只在 §11 append 一行说明。

D2b（KEDA 臂）仍按 §9 不立项：H1 未站住，对照没有对象。本协议不复活 D2b。

## 2. 要回答什么

单臂剂量-响应，自变量是 `scaleDownStabilizationSeconds`，因变量是副本-分钟和
窗口内失败数。只问一句：默认 60s 在本场景里有没有实证支持。

不问 KS 与 HPA 谁赢，D2a 的 §4 判定线已经封板，H1 未站住。本协议没有两臂对照，
不做符号检验，不做胜负宣告，不产出「快多少倍」这类结论。HPA 轮只是同批环境锚点。

## 3. 设计（先写死）

5 个窗口水平：0 / 30 / 60 / 120 / 300 秒。每水平 3 轮起，上限 5 轮（§8 自适应）。
HPA 同批 3 轮锚点。总轮数 18 到 28 轮。

串行单臂，顺序按块交错，消掉时间漂移对每个水平的系统性偏置：

| 块 | 顺序 | 轮数 |
|---|---|---|
| 1（正序） | S0-1 S30-1 S60-1 S120-1 S300-1 A1 | 6 |
| 2（倒序） | S300-2 S120-2 S60-2 S30-2 S0-2 A2 | 6 |
| 3（正序） | S0-3 S30-3 S60-3 S120-3 S300-3 A3 | 6 |

S0 在块 1 第 1 个、块 2 最后、块 3 第 1 个；S300 在块 1 最后、块 2 第 1 个、
块 3 最后，两端均衡。补轮 S{w}-4 / S{w}-5 追加在块 3 之后，按窗口升序。

`run_id` 命名写死：`S{窗口秒数}-{该水平第几轮}` 是 KS 轮，`A{第几轮}` 是 HPA 锚点。
脚本从 `run_id` 解析计划窗口，与 `meta.window_seconds` 比对（§7 规则 9）。
`--pair` 只作记录，本协议没有配对设计，不做配对差。

每轮删 `bench` 命名空间重部署，迟滞、冷却与 `belowTargetSince` 一起归零，上一轮的
窗口计时不会带进下一轮。不跨批次拿 D2a 五轮或 pilot 三轮来比。

## 4. 判定线（写死，结果出来前入库）

主指标是副本-分钟（长表 CSV 阶梯积分，口径同 D2a）。次指标是窗口内失败数，
定义在 §5。判定线比对的是**各水平均值的极差**，不是单轮极差。

| 量 | 阈值 | 依据 |
|---|---|---|
| 副本-分钟跨水平均值极差 | 2.0 副本-分钟 | D2a 每臂 σ≈0.9，2.0 约 2σ |
| 窗口内失败数跨水平均值极差 | 20 条 | pilot 窗口内 KS σ≈23.3，20 约 1σ |

低于阈值记「无可测影响」，达到或超过记「有可测影响」。两个阈值和「均值极差」
这个口径都在采集前锁定，`hack/sweep_analyze.py` 只做机械比对。

协议完成度闸门：5 个水平各有至少 3 个 VALID 轮才比对判定线。没跑完就写
「未完成协议」，不提取任何方向性结论（沿用 d2a-protocol §10）。半份曲线算出来的
极差不作数。

三种结局的措辞现在就定：

1. 两者都无可测影响：写「默认 60s 缺乏本场景的实证支持，维持现状并标注为未校准」。
   不写「60s 是对的」，也不写「窗口没用」。
2. 有可测影响且曲线单调：如实报告形状和方向，不宣告哪个窗口最优，不挑点。
3. 曲线不单调：如实报告，不平滑、不插值，写「窗口长度与两个指标在本场景内未呈现
   单调关系」。

一律禁止：不补 p 值，不做检验，不升格为「KubeStasis 比 HPA 好/差」的结论，不改
D2a 的判定线与实验数字，不挑好看的水平。`hack/sweep_analyze.py` 只描述，§5.4
的统计封板继续有效。

## 5. 统计段口径（定稿）

窗口内失败数 = 失败事件里 `0 <= t <= meta.duration` 的条数，`t` 是相对
`meta.started_at` 的秒数。预热期 `t < 0` 单独列作诊断项，不进任何判定线。
`t > duration` 若出现，报出来，说明采集起点或日志抓取时点偏了。

起因是 [telemetry-pilot-results.md §6](telemetry-pilot-results.md)：轮末
`loadgen stats` 的累计 `fail` 把 `started_at` 之前的预热期算进去了（loadgen 在
`wait_ready` 后就开始打流，脚本还要 port-forward 和 `qps > 0` 探测），而预热长度
随 Pod 调度和就绪速度波动。pilot 的 P1/P3 预热期各贡献 108/106 条，占各自总数
一半左右。用这个累计值做触发线，线会随预热抖动乱跳。

按窗口内口径复算 pilot 三轮（`python hack/d2a_failalign.py --dir
docs/benchmark/telemetry-pilot --scope`）：KS 两轮 87 / 120，均值 103.5，
样本 sd 23.3，CV 0.225；D2a 原口径五轮 120/704/112/669/120 的 CV 是 0.904。
方差大头确实在窗口外那段。n=2 只是先验，正式方差用扫描每水平前 3 轮现算。

不改 `benchmark.sh` 的采集起点。改了会破坏与 D2a 11 轮、pilot 3 轮产物格式的
一致性，而且事件流已经带逐条时间戳，切分放在分析侧就够了。实现是
`hack/d2a_failalign.py --scope`，`sweep_analyze.py` 直接调它的 `scope()`。

## 6. 控制变量（全部固定）

| 项 | 值 |
|---|---|
| 时间线 | `--duration 1140`，0/120/360/480/600 五段切换 |
| 负载 | 稳态 12 QPS、突发 150 QPS，`CPU_SPIN_MS=8` |
| controller | `kubestasis:d2a`，digest 逐轮写进 meta，`--prometheus-window=5m --heal-cooldown=3m --leader-elect`，不带 webhook |
| 冷却 / 迟滞 / 渐进缩容 | 全部走 CRD 默认值，不为压测调参 |
| 负载镜像 | `kubestasis-demoapp:v2-telemetry`（两臂一致，要事件流） |
| 采集开关 | `--telemetry` 必开，轮末落 `failures.jsonl` 与 `pod-events.json` |
| 清场 | 每轮删 `bench` 命名空间重部署 |

唯一变化是 `--window N`。窗口 0 的语义在 `internal/scaler/engine.go`：
`window <= 0` 直接跳过窗口逻辑；CRD 字段是 `*int32`，显式 0 不会被
`+kubebuilder:default=60` 吞掉（`hysteresisPercent` 那个坑已经修过）。
`hack/benchmark.sh --window` 用 awk 往临时清单的 `spec.scaling` 注入，仓库里的
`arm-*.yaml` 保持原样，不传 `--window` 时 meta 一个字段都不多写。

窗口 300 与 HPA 的 300s 稳定窗口数值相同，实现不同：HPA 看的是全局历史最大
副本数，KS 看的是信号连续低于目标的计时。不做等价解读。

## 7. 判废（9 条，机器判，人不能推翻）

1 到 6 沿用 [d2a-protocol.md §6](d2a-protocol.md) 的六条机器规则，实现在
`hack/d2a_analyze.py` 的 `invalidations()`，本协议不另写一套。再加三条，实现在
`hack/sweep_analyze.py`：

7. `failures.jsonl` 缺失，或 `meta.failures_events` 少于该轮累计 `fail` 的 80%。
   日志被 kubelet 轮转裁掉时事件流是残缺的，残缺数据不拿来分析。
8. `meta.demoapp_image` 不是 `kubestasis-demoapp:v2-telemetry`，或 `telemetry != 1`。
9. 窗口值与 `run_id` 计划不符：水平不在 5 个登记值里、S 前缀轮不是 KS 臂、
   A 前缀轮不是 HPA 臂、HPA 锚点误带 `window_seconds`、meta 缺该字段或值不一致、
   `run_id` 不符合命名规则。

判废轮的数据留档，按同一窗口补 1 轮，每水平最多补 2 轮。补完仍不足 3 个
VALID 轮就停，如实写「未完成协议」，不凑数。补轮编号 S{w}-4 / S{w}-5。

## 8. 自适应补轮（写死）

每水平先跑 3 轮，用这 3 轮的窗口内失败数算 CV。CV > 0.5 且 n < 5 就补到 5 轮。
副本-分钟每水平 2 轮够画（D2a 每臂 σ≈0.9），失败数才需要 3 到 5 轮。

补轮依据是方差，不涉及方向或胜负，规则在采集前锁定，由脚本机械给出建议，人不挑。
0.5 这个界来自 §5 的两组先验：切掉预热期后 CV 0.225，原口径 CV 0.904，中间取界。
`hack/sweep_analyze.py` 的 `group_stats()` 输出「补到 3 轮 / 补到 5 轮 / 无需补轮」。

## 9. 边界

- 单节点、单应用、CPU 忙等模拟、合成流量。不外推到多节点、混部、真实业务流量回放。
- burst loadgen 在 600s 撤到 0 副本后 Pod 已删，日志取不到；稳态 loadgen 全程在。
  「burst 0 条事件」不能读成「burst 没有失败」。
- Pod 终止事件来自 Kubernetes Event，可能被聚合压缩；缩容时刻是 CSV 每 5s 采样的
  下降点，最多滞后 5s。真正的决策时刻在 `kubestasis_scaling_decisions_total`，
  本协议没读它。
- D2a 的 11 轮和 pilot 的 3 轮不回填，判定线与实验数字一字不动。
- 本协议不回答 D2a 的双峰（120/669）怎么来的。那是
  [telemetry-pilot-results.md §5](telemetry-pilot-results.md) 里标了「待验证假设、
  不是结论」的另一次实验，要做得另起协议。
- 协议执行完毕后再写结果文档。本文不含任何结果数字。

## 10. 时间与止损

每轮约 20 到 22 分钟墙钟（pilot 实测 20 分 21 秒，D2a 每轮约 22 分钟）。18 轮
约 6 到 6.5 小时，补到 28 轮约 10 小时。写结果文档和六处同步另算 2 到 3 小时。

采集必须连续轮询后台任务。D2a 的 run-04 第一次在无人轮询时被宿主挂起约 10 分钟，
挂钟继续走，恢复后循环条件直接满足而退出，数据截断但 §6 的机器规则判 VALID
（规则只看采样间隔，不看总时长）。这个教训不靠「记得小心」，靠人不离屏。

止损：累计判废超过 6 轮，或同一窗口连续 2 轮 INVALID，就停，写「未完成协议」。
3 自然日硬上限。本地零成本，不租卡。

## 11. 产物与复算

```
docs/benchmark/stabilization-sweep/run-S{w}-{n}.{csv,meta.txt,failures.jsonl,pod-events.json}
docs/benchmark/stabilization-sweep/run-A{n}.*
docs/benchmark/stabilization-sweep-results.md   （执行完毕后写）
```

```bash
python hack/sweep_analyze.py --selftest                     # CI docs 门跑这个
python hack/sweep_analyze.py --dir docs/benchmark/stabilization-sweep
python hack/d2a_failalign.py --dir docs/benchmark/stabilization-sweep --scope
bash hack/benchmark.sh --arm ks --run-id S30-1 --pair 1 --window 30 --telemetry \
    --demoapp-image kubestasis-demoapp:v2-telemetry \
    --out docs/benchmark/stabilization-sweep
bash hack/benchmark.sh --arm hpa --run-id A1 --pair 1 --telemetry \
    --demoapp-image kubestasis-demoapp:v2-telemetry \
    --out docs/benchmark/stabilization-sweep
```

每轮的 meta 由脚本写，事件由轮末 `kubectl logs` 全量筛取，计数全部由脚本现算，
不手填。

## 12. 修订记录（append-only）

| 日期 | 修订 | 理由 |
|---|---|---|
| 2026-12-05 | 初版入库，首轮采集前 | 判定线、统计段、补轮规则与 9 条判废全部先于数据锁定；配套工具链（统计段口径、`--window`、分析脚本自测）同批入库 |
| 2026-12-05 | 入库 commit `9e9c768`（首轮采集前），与配套工具链同批推送 | §12 append-only 记下判定线的锁定凭证；扫描轮次尚未采集，判定线此后不得改动 |
| 2026-12-06 | 执行完毕：18 轮起 + 按 §8 机械补 10 轮 = 28 轮（5 档各 5 轮 KS + 3 轮 HPA 锚点），全 VALID、9 条判废零触发；结果见 [stabilization-sweep-results.md](stabilization-sweep-results.md) | §12 append-only 记下执行事实。**判定线、统计段口径、补轮规则与 9 条判废一字未动**；采集期间只按 §7 规则 7 字面修正 `sweep_analyze.py` #7 对零失败轮的误判（不改判废口径、不动已采数据），并给 `--selftest` 补零失败轮用例 |
