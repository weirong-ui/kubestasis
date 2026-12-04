# 失败请求遥测 pilot 协议（2026-12-04）

> 判定线先于数据：本文在首轮采集前入库，commit 记在结果文档里。
> 状态：**协议已锁定，尚未采集**。这不是稳定窗口扫描，不改
> `scaleDownStabilizationSeconds`，不产生胜负结论。

## 1. 要回答什么

[d2a-results.md §5](d2a-results.md) 里 KS 五轮失败数是 112/120/120 与 669/704 两档，
副本变更次数却几乎一样（run-03、run-07 都是 7 次变更、3 次缩容）。11 份 meta
只有轮末聚合计数，分不出是错误类型不同，还是失败集中在某几个缩容窗口。

[failure-telemetry.md](failure-telemetry.md) 已把采集能力补齐：逐条失败事件带 UTC
时间戳和八类错误类型，Pod 终止事件另存，三路时间能对齐到 `started_at`。pilot
用最小轮数验证这条链路在真集群里确实出数据，并把观测单位从「每轮一个总数」换成
「每次失败一条事件」。

只回答两个可观察问题：

1. 失败事件的 `kind` 分布长什么样，大数和小数两档是不是由同一类错误撑起来的；
2. 失败时刻是否集中在 CSV 里 `replicas` 下降点附近，与 `Killing` /
   `SuccessfulDelete` 的时差有多大。

## 2. 没有判定线（写死）

pilot 不设胜负判定线、不做检验、不做统计推断，也不产出「KS 比 HPA 差多少倍」
这类结论。协议 §4 的单侧符号检验只属于 D2a，§5.4 已经封板。跑完只写描述统计
和机理线索，不许事后补一个 p 值，也不许挑好看的轮次。

若三轮数据支持不了任何解释，就写「双峰仍未解释，需要补什么」，不凑结论。

## 3. 轮数与设计（先写死）

3 轮，串行单臂，顺序固定：

| 轮次 | 臂 | 用途 |
|---|---|---|
| P1 | ks | 兼工具链冒烟，验证 `failures.jsonl` 真的产出 |
| P2 | hpa | 环境锚点，看错误类型分布是不是 KS 特有 |
| P3 | ks | 第二笔 KS 样本，看两轮会不会落在不同档 |

`--pair` 只用作记录，pilot 没有配对设计，不做配对差。不跨批次与 D2a 五轮做统计
比较：D2a 用 `kubestasis-demoapp:v1-bench`，pilot 用 `v2-telemetry`，负载镜像不同；
HPA 基线也不是同一批，评审 §2 已经指出两轮 HPA 绝对水平不能并排。

补轮规则：任一轮判废，按同一臂补 1 轮，最多补 2 轮。补完仍不足 3 个有效轮就停，
如实报告，不凑数。补轮的 `run_id` 用 P1B / P2B / P3B。

## 4. 控制变量（全部固定）

| 项 | 值 |
|---|---|
| 时间线 | `--duration 1140`，0/120/360/480/600 五段切换 |
| 负载 | 稳态 12 QPS、突发 150 QPS，`CPU_SPIN_MS=8` |
| controller | `kubestasis:d2a`（digest 逐轮写进 meta），`--prometheus-window=5m --heal-cooldown=3m --leader-elect`，不带 webhook |
| 缩容稳定窗口 | CRD 默认 60s，pilot 不扫参数 |
| 清场 | 每轮删 `bench` 命名空间重部署，迟滞/冷却/窗口状态归零 |
| 负载镜像 | `kubestasis-demoapp:v2-telemetry`（两臂一致） |

唯一变化是 `--telemetry` 开关和 `--demoapp-image`。窗口值、冷却、Prometheus
采集间隔、heal-cooldown 一律不动。

## 5. 判废

沿用 d2a-protocol §6 的六条机器规则（`hack/d2a_analyze.py` 的 `invalidations`），
再加两条，都由脚本或 meta 判定，不靠人眼看：

7. `failures_file` 缺失、`failures_events=0`，或事件数少于该轮稳态 `fail` 聚合数的
   80%。日志被 kubelet 轮转裁掉时事件流是残缺的，残缺数据不拿来分析。
8. meta 里 `demoapp_image` 不是 `kubestasis-demoapp:v2-telemetry`，或 `telemetry`
   不等于 1。

判废轮的数据留档，不进描述汇总。

## 6. 产物与复算

```
docs/benchmark/telemetry-pilot/run-P1.{csv,meta.txt,failures.jsonl,pod-events.json}
docs/benchmark/telemetry-pilot/run-P2.*
docs/benchmark/telemetry-pilot/run-P3.*
docs/benchmark/telemetry-pilot-results.md
```

```bash
python hack/d2a_failalign.py --dir docs/benchmark/telemetry-pilot
python hack/d2a_failalign.py --selftest
bash hack/benchmark.sh --arm ks --run-id P1 --pair 1 --telemetry \
    --demoapp-image kubestasis-demoapp:v2-telemetry
```

每轮的 `meta` 由脚本写，`failures.jsonl` 由轮末 `kubectl logs` 全量筛取，
不手填任何计数。

## 7. 边界

- D2a 的 11 轮不回填，判定线和实验数字一字不动。
- burst loadgen 在 600s 撤到 0 副本后 Pod 已删，日志取不到；稳态 loadgen 全程在。
  「burst 0 条事件」不能读成「burst 没有失败」。
- Pod 终止事件来自 Kubernetes Event，默认保留 1h，可能被聚合压缩；它是时刻线索，
  不是精确的 Pod 生命周期账本。
- 缩容时刻是 CSV 每 5s 采一次 `replicas` 的下降点，最多滞后 5s。真正的决策时刻
  在 `kubestasis_scaling_decisions_total` 里，本 pilot 没读它。
- 负载镜像变了：服务端 HTTP handler 一行没改，`-loadgen` 分支多了一行 stdout
  写入。不排除它对打流时序有轻微影响，所以 pilot 的失败聚合数不与 D2a 的
  120/669 做检验，只拿来核对事件流是否完整（判废规则 7）。
- pilot 跑完才另写稳定窗口扫描协议。pilot 数据只用来定观测单位、判方差有没有
  降下来、以及扫描每水平要几轮，不用来判默认 60s 窗口好不好。

## 8. 修订记录（append-only）

| 日期 | 修订 | 理由 |
|---|---|---|
| 2026-12-04 | 初版入库，首轮采集前 | 判定线先于数据；把「不设判定线」也写死，防止跑完事后补检验 |
| 2026-12-04 | 执行完毕：3 轮 P1/P2/P3 全部 VALID，未补轮，判定线未动。结果见 [telemetry-pilot-results.md](telemetry-pilot-results.md)；双峰未复现也未解释，按 §2 不凑结论 | append-only 记录执行事实 |
