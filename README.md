# KubeStasis

一个 `App` CR 管住 Kubernetes 应用的**伸缩、自愈、准入**。伸缩与自愈在同一个 Reconcile 内判断，准入由同一 manager 进程里的独立 Webhook Server 处理。每次伸缩评估都打点，包括"评估了但没动"，所以"刚才为什么没缩"能直接查。

**30 秒看懂**

- 打 500 QPS：读 Prometheus 里的 QPS，1 个副本拉到 5 个；停流后先挡 5 轮，稳定窗口走满才缩回 1
- 发一个必崩的镜像：先摘坏副本，冷却期内复发就按 ReplicaSet 回滚到上一个健康版本
- 准入期：拦住 `:latest`、非法探针、副本数越界，错误配置进不了集群

**跑起来**

```bash
make docker-build IMG=kubestasis:dev
make deploy-webhook IMG=kubestasis:dev
kubectl apply -f config/samples/app_v1alpha1_app.yaml
```

**重复实验跑完了（2026-12-03），首页那个数没有站住**：v1 的"副本-分钟 −12.5%"是双组同跑、无缩容稳定窗口的旧代码（`565b0fb`）上的单次观察；D2a 十轮串行 ABBA 加一轮备用，5 个配对差**全部为正**——含稳定窗口的 D2a 采集版本（`de22629`）上，KubeStasis 副本-分钟比 HPA 高（均值 +5.0），k=0/5，H1 未站住，判定线是开跑前写死的（[协议](docs/benchmark/d2a-protocol.md)）。机理就是版本声明预测的那条：60s 稳定窗口加渐进缩容把缩容往后拖，KS 五轮在 19 分钟窗口内没回到 1 副本（HPA 平均 345s 回 1），v1 的"短暂空闲会缩"和"扩容更快"也没在串行口径下复现。被重复实验确证的只有误缩容修复：v1 观察到的那次误缩容，5 个 KS 轮里出现 0 次。完整结果、判废记录与两次执行事故见[报告](docs/benchmark/d2a-results.md)。

**稳定窗口扫描也跑完了（2026-12-06）**：0/30/60/120/300 五档各 5 轮、共 28 轮，判定线先于数据。副本-分钟随窗口单调递增（71.87 → 80.85），但窗口内失败数不单调且被零膨胀主导——判定线比较的 25 个 KS 轮里 13 轮为 0；全 28 轮窗口内 1483 条失败中 1480 条落在突发#1 扩容期，缩容/空闲段只有 3 条。两项判定线的机械比对都记为「有可测影响」，但这只是极差过线，不是显著、不是因果，也没有给出支持默认 60s 的实证：**维持 60s 并标注为未校准**，不宣告任何窗口最优，不做检验、不补 p 值。详见[扫描结果](docs/benchmark/stabilization-sweep-results.md)。

**定位**：不是 HPA 替代品，也不打算被生产采用。它是一个把"看指标伸缩 + 看故障自愈"放进同一个 Reconcile、由同一 manager 进程提供准入校验的实现研究，每条能力附可复算的证据和失败记录。什么时候该用、什么时候不该用，见下一节。

[![CI](https://github.com/weirong-ui/kubestasis/actions/workflows/ci.yml/badge.svg)](https://github.com/weirong-ui/kubestasis/actions/workflows/ci.yml)
[![Tests](https://img.shields.io/badge/tests-163%20cases-brightgreen)](docs/STATUS.md)
[![Go](https://img.shields.io/badge/Go-1.22%2B-00ADD8?logo=go)](https://go.dev)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

## 先看证据

| 能力 | 证据（点开即实录，含命令与原始输出） |
|---|---|
| 按 QPS 伸缩 | [500 QPS 打流 → 1→5 副本；停流后渐进缩回 1](docs/demo/01-scaling.md)（集群内真 Prometheus 按 Pod 抓取） |
| 分级自愈 | [crash 版本发布 → L2 摘除 → L3 按 ReplicaSet 回滚](docs/demo/02-self-healing.md)（CI 里有同链路回归断言） |
| vs 原生 HPA | [D2a 重复实验（10 轮串行 ABBA + 1 备用，判定线先于数据）](docs/benchmark/d2a-results.md)：D2a 采集版本 `de22629` 的 5/5 个配对里 KubeStasis 副本-分钟**更高**（均值 +5.0），H1 未站住；被确证的只有误缩容修复（5 个 KS 轮 0 次，v1 观察到的那次已被稳定窗口关掉）。v1 单次对比（−12.5%，采于 `565b0fb`、稳定窗口落地前、双组同跑口径）已按协议 §7 降级为单次观察（[v1 报告](docs/benchmark/hpa-vs-kubestasis.md)，五轮废数据逐轮归因、输掉的项都在里面；原始 CSV 可复算） |
| 可观测性 | [Grafana 面板实测截图](deploy/monitoring/README.md)——4 行 16 个面板，含一次真实的 2→1→2（稳定窗口挡缩容、到点缩、再扩）；同目录还有录制规则与"伸缩引擎休眠"告警 |
| 稳定窗口默认值 | [缩容稳定窗口扫描（28 轮，判定线先于数据）](docs/benchmark/stabilization-sweep-results.md)：副本-分钟随窗口单调递增（71.87 → 80.85），窗口内失败数不单调且被零膨胀主导（判定线比较的 25 个 KS 轮里 13 轮为 0；全 28 轮窗口内 1483 条失败里 1480 条落在突发#1 扩容期，缩容/空闲段 3 条）；两项机械比对都「有可测影响」但都不是显著或因果，**默认 60s 仍未校准**、维持现状，不宣告任何窗口最优 |
| AI 推理信号 | [实测记录](docs/benchmark/vllm-inference-run-2026-11-20.md)：真实 vLLM + 单卡 T4 上 QueueDepth 244 / TTFT p95 76s 越线，副本 `1 → 3 → 2 → 1`；补跑单信号隔离让 KVCacheUsage 峰值 1.000 越线、独立触发 `1 → 2 → 3`。三条信号各自在真指标上触发过决策（非同一轮同时越线）。n=1，扩出的副本不承接流量，不是端到端弹性 |
| 全部能力/限制/踩坑 | [docs/STATUS.md](docs/STATUS.md)（唯一可信账本，含"已知不解决的问题"） |

CI 六道门：`docs`（必需文档 + 图片 + 正文/锚点链接 + 一致性门 + 脚本自测）/ `build`（gofmt + vet + 163 用例 + `-race` 数据竞争检测）/ `envtest`（真实 apiserver 的控制循环回归，4 条链路）/ `chart`（helm lint + 双形态渲染 + CRD 逐字节 diff）/ `e2e`（kind 真集群跑通伸缩、自愈、Webhook 负向用例）/ `image`（多架构 + cosign 签名）。

## 什么时候该用，什么时候不该用

先回答最常被问的那个问题：**这里每一块能力都有成熟实现——伸缩是 KEDA/HPA，金丝雀回滚是 Argo Rollouts，准入是 Kyverno/Gatekeeper，垂直伸缩是 VPA。** KubeStasis 的差异只有一条：把伸缩与自愈收敛进同一个 Reconcile，准入仍走独立 Webhook，并且每个伸缩决策都留下可核对的记录。这条差异值不值得，取决于你拿它做什么。

**不要用它的情况**

| 情况 | 为什么 | 该用什么 |
|---|---|---|
| 团队已经在用 KEDA + Argo Rollouts | 成熟项目的组合覆盖了这里绝大多数功能，有人维护、有社区、有升级路径；换成一个自研 Operator 只增加风险 | KEDA（伸缩）+ Argo Rollouts（金丝雀/回滚）+ Kyverno 或 Gatekeeper（准入） |
| 核心生产链路、要 SLA | 默认单副本；双副本选主与接管已实测（[ha-verification.md](docs/ha-verification.md)），三节点 kubeadm 演练补了分区与进程冻结下的选主语义、节点级故障行为、多节点反亲和真实分散（[node-failure-drill.md](docs/drill/node-failure-drill.md)；D2/D5 两轮因注入边界按判定线记为异常，S3b 补齐分区）；Webhook 双副本准入仍未覆盖。准入 `failurePolicy=Fail` 且证书自签、Prometheus 单点、CRD 只有 v1alpha1 无 conversion 同样还在，见 [STATUS §七](docs/STATUS.md) | 成熟方案 + 平台团队兜底 |
| 垂直伸缩 / 有状态 / 多集群 | 明确不做，原因写在[设计权衡](#设计权衡) | VPA、对应领域的 Operator、Karmada |

**它适合被看/被跑的情况**

1. **想看清一个 Operator 的控制回路怎么才算写扎实**：六种信号如何取最紧急者、迟滞带为什么只挡缩容、缩容稳定窗口的状态为什么必须放 status 而不是内存、status 先于 spec 写入的顺序为什么只作防御性保留（run4 连跳的归因未证实，见 [D2a 结果](docs/benchmark/d2a-results.md)）——每条都有代码注释、单测、以及一次真实翻车记录。
2. **需要"决策可审计"的小规模场景**：每次评估（包括"评估了但没动"）都带固定 reason 枚举打点，配面板能直接回答"刚才为什么没缩"。

**功能重叠对照（同一件事，两种做法）**

| 能力 | 成熟实现 | KubeStasis 的做法与差异 | 代价 |
|---|---|---|---|
| 指标驱动伸缩 | KEDA / HPA + prometheus-adapter | 六种信号（QPS/P99Latency/ErrorRate/QueueDepth/TTFT/KVCacheUsage）与自愈在同一个 Reconcile 内判断；准入由独立 Webhook 处理 | 没有 KEDA 的 scaler 生态，也没有它的社区验证 |
| 金丝雀与自动回滚 | Argo Rollouts | 只做"观察错误率超阈值回滚"，不做按权重引流 | 不是流量治理，灰度粒度粗 |
| 准入策略 | Kyverno / Gatekeeper | 策略写死在 webhook 里（镜像 tag、replicas、探针） | 不可用 Rego/CEL 扩展，改策略要改代码 |
| 决策可观测 | 各家都有指标，但通常只报结果 | 结果 + 未动作原因（固定枚举）+ 录制规则 + 现成面板 | 指标基数随 App 数线性增长，未做大规模验证 |

## 它长什么样

```yaml
apiVersion: kubestasis.io/v1alpha1
kind: App
metadata:
  name: order-service
spec:
  image: registry.example.com/order-service:v1.2.0   # 禁止 latest（Webhook 拦）
  replicas: 3
  port: 8080
  resources:                        # 透传到托管 Deployment
    requests: {cpu: 250m, memory: 128Mi}
    limits:   {cpu: 500m, memory: 256Mi}
  env:
    - name: LOG_LEVEL
      value: info
  scaling:                          # 省略则不做伸缩决策
    minReplicas: 2
    maxReplicas: 20
    cooldownSeconds: 120            # 冷却窗口：窗口内拒绝缩容，扩容不受限
    metrics:
      - {type: QPS, target: "1000"}        # 每 Pod 目标
      - {type: P99Latency, target: "200ms"}
  health:                           # 省略则不做自愈
    strategy: graduated             # graduated = L1 扩容 → L2 摘除 → L3 回滚
    canary:
      enabled: true
      observationSeconds: 300
      errorRateThreshold: "0.01"
```

`apply` 之后由控制器接管：创建/对齐 Deployment 与 Service、写回 `status`（真实就绪副本数、`Available`/`Progressing` Conditions）、发 Events 审计。

## 实测 vs 原生 HPA

同一镜像（每请求 8ms CPU 忙等）、同一资源（250m/500m）、同一副本区间（1–5），同样的突发流量时间线；唯一变量是伸缩器。
HPA 用 CPU 50%（全默认行为），KubeStasis 用 QPS 16/Pod（默认迟滞 10% + 冷却 120s + 渐进缩容 20% + 稳定窗口 60s）。

**D2a（2026-12-03，采集版本 `de22629`）：10 轮串行 ABBA + 1 备用轮，判定线先于数据入库**

| 配对 | d = 副本-分钟(KS) − 副本-分钟(HPA) |
|---|---|
| 1 | +4.5 |
| 2 | +3.8（HPA 轮为备用 run-11，原轮被判废：基线期副本数 >1） |
| 3 | +4.9 |
| 4 | +5.0 |
| 5 | +6.9 |

k = 0/5，H1（KS 副本-分钟低于 HPA）未站住，且 5 个配对方向一致反向。机理：60s 缩容稳定窗口加渐进缩容把缩容往后拖——**KS 五轮在 1140s 窗口内一次都没回到 1 副本**（尾态 2–3 个，HPA 平均 345s 回 1）；空闲#1 末两臂都是 5（v1 里 KS 缩到 4 的行为已被稳定窗口改变）；扩容响应中位 45 vs 45 打平。**被确证的只有误缩容修复**：v1 观察到的突发#2 起点误缩容，5 个 KS 轮里 0 次。每轮判废、次指标、两次执行事故见 [d2a-results.md](docs/benchmark/d2a-results.md)。

**v1（历史机制演示，已被 D2a 覆盖）：双组同跑单次对比，采于 `565b0fb`（稳定窗口落地之前）**

> **版本限定**：下表复算的是 run5（commit `565b0fb`）那次运行，采于缩容稳定窗口（`1301365`）落地之前。D2a 采集版本 `de22629` 不再有突发#2 起点的误缩容，回到 1 副本也更慢，副本-分钟优势预期缩小。完整说明见[报告开头的版本声明](docs/benchmark/hpa-vs-kubestasis.md)。

<!-- BENCH_TABLE -->
| 指标 | 原生 HPA | KubeStasis |
|---|---|---|
| 空闲#1 结束时副本数 | 5 | 4 |
| 全程副本-分钟 | 72.8 | 63.7（-12.5%） |
| 空闲后回到 1 副本 | 385s | 450s（渐进缩容的代价） |

只留三行能说明问题的。扩容响应那次是单次观察，HPA 侧自身噪声 σ≈8s，组间差够不上结论，不进这张表，只留在[报告](docs/benchmark/hpa-vs-kubestasis.md)里；重复实验已经跑完，结论在上面那张配对表。这三行是机制演示，说明没有稳定窗口时这套策略会怎么表现；D2a 采集版本 `de22629` 含 60s 稳定窗口，十轮里没有复现。

输掉的那几项（突发#2 起点的一次误缩容、失败请求数）和五轮废数据的逐轮归因也在报告里，包括每轮 CSV 的存档情况。

口径与原始 CSV：[v1 报告](docs/benchmark/hpa-vs-kubestasis.md)、[D2a 结果](docs/benchmark/d2a-results.md)。复算与重跑入口见 [docs/benchmark/repro.md](docs/benchmark/repro.md)。

## 观测面板

决策过程不是黑盒：每次评估（包括"评估了但没动"）都打点，配合录制规则与 Grafana 面板可以直接回答

> 刚才为什么没缩？是稳定窗口在挡，还是信号本来就没掉？

![KubeStasis Grafana 面板](docs/assets/grafana-dashboard.png)

上图的 2→1→2 是真实一次：停流后信号掉下来，稳定窗口连挡 5 轮（`stabilizing` 决策），窗口走满才缩到 1；重新打流后按冷却窗口扩回 2。
面板、录制规则、导入方式见 [deploy/monitoring/](deploy/monitoring/README.md)。

## 快速开始

需要 Kubernetes 1.28+，kind / minikube / Docker Desktop 均可。

```bash
make docker-build IMG=kubestasis:dev
make deploy-webhook IMG=kubestasis:dev       # 含 Admission Webhook（自签证书，不依赖 cert-manager）
kubectl apply -f config/samples/app_v1alpha1_app.yaml
kubectl get app sample -w                    # PHASE 到 Stable、READY 追上 DESIRED 即成功
kubectl get events --field-selector reason=KubeStasisScaleUp
```

不带 Webhook 用 `make deploy`；Windows 无 `make` 时用等价命令：`kubectl kustomize config/webhook-enabled | sed 's|IMG_PLACEHOLDER|kubestasis:dev|g' | kubectl apply -f -`。
伸缩需要 `--prometheus-url` 指向可用的 Prometheus（不配则伸缩休眠，其余功能不受影响）。

跑不通就开 [Issue](https://github.com/weirong-ui/kubestasis/issues/new/choose)，附 `kubectl get events` 的输出。上面写的步骤真跑挂了，那是文档的 bug，不是你的。

### 用 Helm 装（完整安装形态）

```bash
helm upgrade --install kubestasis charts/kubestasis -n kubestasis-system --create-namespace \
  --set image.repository=ghcr.io/weirong-ui/kubestasis \
  --set prometheus.url=http://prometheus.monitoring:9090 \
  --set webhook.enabled=true
```

不带 `image.tag` 时 chart 用 `appVersion`，它和 `values.yaml` 里的默认值都指向 GHCR 上真实存在的 commit sha（image job 只推 commit sha 与 `latest`，没有语义化版本 tag）。要换版本就显式 `--set image.tag=<已发布的 commit sha>`，不要用 `latest`。webhook 证书默认用渲染期自签（零外部依赖），也可切 cert-manager；完整参数表与 kustomize→Helm 迁移注意见 [charts/kubestasis/README.md](charts/kubestasis/README.md) 的「values 参数表」与「注意事项」两节。
伸缩决策自带 Prometheus 指标（`kubestasis_scaling_decisions_total` 等，查询示例见 `deploy/monitoring/recording-rules.yaml`），manager 的 metrics Service 开在 8080。

## 设计权衡

这一节记录**为什么这样做、放弃了什么**——代码能看出"做了什么"，看不出"为什么不是另一种做法"。

**为什么明知 KEDA / Argo Rollouts / Kyverno 都存在，还要写一个？**
因为想验证一个具体假设：把伸缩与自愈收敛进**同一个** Reconcile 与状态机，并由同一 manager 进程提供准入，是否能在"决策可审计"和"少一套控制面"上换到真实收益。准入本身是独立的同步 Webhook 请求，不参与 Reconcile。验证方式不是论证，是数据——压测报告里那句"信号红利不是实现优劣"就是必须先被证伪或证实的命题，KEDA 组对照（同查询、同目标、同时间轴）是把它分开的手段。D2a 重复实验已经跑完：H1 未站住、5 个配对差方向一致反向（[d2a-results.md](docs/benchmark/d2a-results.md)），按 D2a 协议 §9 的写法，"D2a 若连 H1 都没站住，KEDA 臂没有对象"，所以 KEDA 对照当前不立项。如果结论是"不值得"，那也是一条有价值的失败记录；这个项目不承诺结论好看，只承诺可复算。

**为什么用迟滞带 + 冷却窗口，而不是单一阈值？**
单一阈值在阈值附近必然抖动：副本数一变，每 Pod 负载就落到阈值另一侧，于是来回扩缩。迟滞带（默认 10%）给"不动"留出死区，冷却窗口（默认 120s）拦住刚扩完就缩的反射式操作，缩容还限制单次步长（20%）。代价是收敛慢于理想值——这是用一点响应速度换稳定性的**主动选择**，不是实现不出来。

**为什么所有 spec 写回都走 Merge Patch + `RetryOnConflict`？**
`Update` 带整对象乐观锁，而 Deployment controller 会持续改 `status`，两边一撞就是 `the object has been modified`。改成"读-算-只 patch 变化字段-冲突重试"，把冲突从事务性问题降级为重试问题。没有换成 `Status().Update()` 单独走子资源，是因为我们要改的是 `spec`（副本数、镜像），不是状态。

**为什么 `Scaling`/`Health` 是指针？**
`omitempty` 对结构体不生效：值类型会把省略的字段序列化成零值对象，`minReplicas: 0` 会违反 CRD 的 `minimum: 1`。这不是理论问题，是真集群上第一轮 Reconcile 就炸出来的。指针让"未设置"和"设为零值"在序列化层面可区分。

**为什么自愈要分三级，而不是直接回滚？**
回滚是最贵、也最容易掩盖问题的动作。L1 扩容吸收瞬时压力、L2 摘除坏 Pod（可能是节点/网络的一过性问题）、只有冷却期内同故障复发才升级到 L3 回滚。分级让"能自愈的不发布"成为默认路径。

**实验口径上还有几条取舍，散在各份协议里，收在一处**

**为什么 D2a 是 10 轮串行 ABBA、用单侧精确符号检验？**
ABBA 让两臂在时间轴上对称采样，压掉笔记本时间漂移（电池、温控、后台任务随时间变化）；符号检验只数 5 个配对差的符号，不假设差值服从什么分布。代价是功效低：4/5 个差为负也只给 p = 0.188，判"方向一致、证据不足"，不许写"确认"或"证明"；5/5 个差都为负才到 p = 0.031。判定线和三种结局的措辞在 2026-11-05 首轮数据落盘前就写死了（[d2a-protocol.md §4/§7](docs/benchmark/d2a-protocol.md)）。

**为什么次指标不做检验，稳定窗口扫描也不补 p 值？**
D2a 的次指标只报中位数、极差和方向计数。多个指标各做一次检验就是多重比较，挑通过的那个说就是挑口径（协议 §2）。扫描协议把统计封在"只描述"里：判定线比的是各水平均值的极差（副本-分钟 2.0、窗口内失败数 20 条），`hack/sweep_analyze.py` 只做机械比对，不检验、不插值、不宣告哪个窗口最优（[stabilization-sweep.md §4](docs/benchmark/stabilization-sweep.md)）。两处都是先写死"不许做什么"，再采数据。

**为什么扫出"有可测影响"还维持 60s、并标未校准？**
28 轮里副本-分钟跨水平均值极差 8.98（过 2.0 线），窗口内失败数极差 80.00（过 20 线），但失败数被零膨胀主导：判定线比较的 25 个 KS 轮里 13 轮为 0，全批 1483 条失败中 1480 条落在突发#1 扩容期。极差过线只说明有可测影响，不是显著，也不是因果，更没有指出 60s 比其他窗口好。协议 §4 在采集前就写死了不补 p 值、不做检验、不升格为胜负结论、不挑好看的水平；结果按第三种结局（曲线不单调）如实报告，默认 60s 维持不变并标注未校准，那是配置处置，不是统计结论（[扫描结果](docs/benchmark/stabilization-sweep-results.md)）。

**为什么 v1 的 −12.5% 主动降级？**
那是双组同跑、无缩容稳定窗口的旧代码（`565b0fb`）上的单次运行。D2a 在含 60s 稳定窗口的采集版本 `de22629` 上重跑，5 个配对差全为正（均值 +5.0），H1 未站住。协议 §7 要求 H1 未达线时把主报告的一句话结论整段改写，不是加脚注。两批数据各自绑定自己的采集提交，不合并、不互相覆盖（[v1 版本声明](docs/benchmark/hpa-vs-kubestasis.md)）。

怎么把仓库里的数字自己算出来、重跑一轮要准备什么，见 [docs/benchmark/repro.md](docs/benchmark/repro.md)。

**放弃了什么（明确不做）**
- **eBPF 无侵入采集**：需要内核态开发与节点特权，收益是省掉应用埋点；对一个演示型项目，成本远大于收益。降为远景。
- **多集群调度**：跨集群联邦是独立课题（调度、网络、状态同步），塞进来只会让主链路不扎实。降为远景。
- **接 HPA 的 custom metrics API**：可以让 HPA 复用我们的指标，但那是在给别人做插件，无法承载"自愈"这个差异点。
- **cert-manager 依赖**：为了"一条命令能起"，改用 `hack/webhook-certs.sh` 自签 + 注入 caBundle；生产环境建议换 cert-manager。

## 项目结构

```
api/v1alpha1/        App CRD 类型 + DeepCopy（group: kubestasis.io）
cmd/                 manager（controller + webhook 同进程）/ demoapp（演示与压测负载）
internal/controller  Reconcile：Deployment/Service/Status/Conditions/Events
internal/scaler      伸缩决策（多信号取 max，决策与执行分离）
internal/healer      分级自愈 + 金丝雀回滚
internal/webhook     Validating + Mutating
pkg/miniinformer     手写 ListWatch/DeltaFIFO/Store/WorkQueue（学习模块，[原理](pkg/miniinformer/README.md)）
test/envtest/        envtest 集成测试：真实 apiserver + etcd 的控制循环回归（4 条链路）
deploy/              demoapp 镜像、demo 与 benchmark 清单
policies/            Kyverno 集群级镜像信任策略（可选）
config/              CRD / RBAC / manager / webhook / kustomize overlay / samples
hack/                webhook-certs.sh、benchmark.sh、方差预检与文档一致性检查
docs/                STATUS 账本、demo 实录、压测报告、系列文章素材
juejin/              已发布稿件快照（发表时的事实，不回改数字）
HOW-TO-START.md      从这套材料起步的步骤说明
```

## 开发

```bash
make run                 # 本地跑（连当前 kubeconfig）
make manifests generate  # 重新生成 CRD/RBAC/DeepCopy
go test ./... -cover     # 单元测试（163 用例）
```

## Roadmap

> 勾选标准：代码已合并**且**能在干净集群复现。只有文档或骨架的阶段不勾。

- [x] P0 脚手架：CRD + Reconcile 管理 Deployment/Service + Status/Conditions + Events
- [x] P1 指标伸缩：Prometheus 多信号 + 冷却/迟滞（[实录](docs/demo/01-scaling.md)）
- [x] P2 分级自愈 + 金丝雀回滚（[实录](docs/demo/02-self-healing.md)，CI 回归）
- [x] P3 Admission Webhook + cosign 签名；Kyverno 策略文件已入库，未做集群实测
- [x] P4 手写 mini-Informer（[设计笔记](pkg/miniinformer/README.md)）
- [x] 压测对比 vs 原生 HPA（[报告](docs/benchmark/hpa-vs-kubestasis.md)）
- [x] Helm Chart（`helm upgrade --install` 真集群验证，含自签/cert-manager 双证书方案）
- [x] 伸缩决策指标（`kubestasis_scaling_*` 四个指标 + recording rules）
- [x] envtest 集成测试（`test/envtest/` 真实 apiserver 控制循环回归，4 条链路，CI 独立 job）
- [x] Grafana 面板入库（4 行 16 格 + 录制规则 + 休眠告警，真集群[截图](docs/assets/grafana-dashboard.png)）
- 远景、不承诺排期：eBPF 采集、多集群

详细的逐条状态、已知坑、不解决的问题：[docs/STATUS.md](docs/STATUS.md)。
AI 参与方式与缺陷的可核验记录：[docs/ai-collaboration.md](docs/ai-collaboration.md)。
控制面双副本的选主、接管与"不重复执行"验证：[docs/ha-verification.md](docs/ha-verification.md)。
三节点 kubeadm 故障演练（节点级容灾、进程冻结与网络分区、反亲和真实分散）：[docs/drill/node-failure-drill.md](docs/drill/node-failure-drill.md)。
想提 PR 或改文档先读：[CONTRIBUTING.md](CONTRIBUTING.md)。

## License

Apache 2.0
