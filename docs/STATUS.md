# KubeStasis 实现状态（真实账本）

> 本文件是**唯一可信的能力清单**。README 的一切对外描述以此为准，每完成一项就把状态改掉。
> 最后更新：2026-12-29（12-29 晚外部评审三条交付面收口：image job 推完后核 chart 默认 sha 的 GHCR manifest、一致性门加第 10 类查全部 md 的相对链接与锚点并改准 README 六道门标签、主 README Helm 示例删掉 `REPLACE_WITH_RELEASED_TAG` 占位符；12-29 外部评审三条呈现面问题收口：Helm 默认镜像 tag 改为 GHCR 上真实存在的 commit sha、v0.1.0 release 正文加修订说明、`charts/kubestasis/README.md` 补齐 values 参数表并关闭 issue #2，`hack/doc_consistency.py` 加第 9 类断言防回归；实验产物、判定线与 `docs/benchmark/` 一字未动，未开新实验。12-19 外部评审两条代码问题收口：`Rollback` 按 owner 校验 RS 历史、`Inspect` 读 Pod 失败回传 `Report.Err` 让控制器 `failOn` 退避重试，补三条回归并做反向验证，徽章 160 → 163。实验结果、判定线、历史产物与 `docs/benchmark/` 一字未动，未开新实验。12-13 演练后的口径收口：README「不要用它的情况」、本文件 §七、ai-collaboration「不写什么」三处「三项残余都未验证」同步为 12-12 演练已观察，保留 D2/D5 异常与 Webhook 双副本准入仍不覆盖；`doc_consistency.py` 第 2 类加三条现实断言防回归，演练结果、判定线与历史产物一字未动。12-12 三节点 kubeadm 故障演练判定线入库，首轮采集前：新增 [drill/node-failure-drill.md](drill/node-failure-drill.md)，把 `ha-verification.md` §六 的三条残余与 standby 决策计数副作用写成七个观察项，判定口径沿用已跑通过的 H2/H3/H4，明确不参与 D2a/稳定窗口判定、不检验不补 p 值、不动历史产物、不把控制面组件容灾写成项目结论；CI docs 门把它列进必需文档。判定线以不含结果的版本先提交，采集后再补结果节。12-11 补实验口径取舍与复现入口：README 设计权衡新增四问，新增 [benchmark/repro.md](benchmark/repro.md) 收拢只读复算与重跑步骤，CI docs 门把它列进必需文档。实验数据、meta、判定线与结论一字未动，未开新实验。12-08 README/主页复查：补齐 `health` 省略时不执行自愈的控制器与引擎守卫，新增 9 条回归用例；修正 Webhook 拓扑、六种信号、Helm 镜像版本示例与 Kyverno 验证状态；D2a 表述绑定采集版本 `de22629`，实验产物与结论未动。12-07 controller-runtime PR 讨论后的口径收口：修掉 `statusPatch` 零值 decision 让 canary / 自愈分支意外刷新 `lastScalingAt` 的 bug（影响范围同日更正，见台账）、删掉 pre-write 与 `updateStatus` 的双写；run4 连跳统一降级为「观察到、归因未证实、D2a 11 轮与 pilot 3 轮未复现」，去掉「已验证的竞态修复」「必先到 cache」等措辞。12-06 稳定窗口扫描 28 轮结论不变，默认 60s 维持并标注未校准。D2a 11 轮、pilot 3 轮、扫描 28 轮与各自判定线一字未动）
> 验收口径：代码能在干净集群上 `deploy → apply App → Available`，且有可复现的证据。
> ⚠️ 项目原名 KubeSentry，2026-11-03 更名 KubeStasis；CRD group 于 2026-11-04 由 `apps.sentry.io` 改为 `kubestasis.io`（不再沿用第三方商标）。

## 一、当前结论

**P0–P4 全部闭环，并补上了唯一缺的量化证据（vs 原生 HPA 压测）**：`apply CR → Deployment + Service → Available` 之外，三条"智能"链路都在真集群上跑通了——
**弹性伸缩**（真实 Prometheus 按 Pod 抓取 + 500 QPS 打流 → 扩容 1→5 → 停流渐进缩回 1，见 [docs/demo/01-scaling.md](demo/01-scaling.md)）、
**分级自愈**（CrashLoop 版本发布 → L2 摘除 → 冷却期内复发自动升级 L3 回滚 → 恢复；金丝雀窗口内错误率超阈值 → 20 秒内自动回滚，见 [docs/demo/02-self-healing.md](demo/02-self-healing.md)）、
**准入控制**（Mutating 默认值注入 + Validating 准入校验，自签证书方案不依赖 cert-manager，`make deploy-webhook` 一键起）。
**P2 自愈链路已进入 CI e2e**（kind 集群里真跑 crash 镜像 → 自动回滚断言），自愈能力不再依赖人工实测。
**伸缩对比**：v1 单次对照见 [hpa-vs-kubestasis.md](benchmark/hpa-vs-kubestasis.md)（−12.5%，采于 `565b0fb`，已被降级）；D2a 重复实验（10 轮串行 ABBA + 1 备用，判定线先于数据）见 [d2a-results.md](benchmark/d2a-results.md)：**H1 未站住，5/5 个配对差为正**（KS 副本-分钟高 5.0），机理是 60s 稳定窗口加渐进缩容把缩容往后拖；被确证的只有误缩容修复（5 个 KS 轮 0 次）。
**稳定窗口校准**：扫描 28 轮（5 档各 5 轮 + 3 轮 HPA 锚点，判定线先于数据）见 [stabilization-sweep-results.md](benchmark/stabilization-sweep-results.md)：副本-分钟随窗口单调递增（71.87 → 80.85），窗口内失败数不单调、判定线比较的 25 个 KS 轮里 13 轮为 0；全 28 轮窗口内 1483 条失败里 1480 条落在突发#1 扩容期；两项机械比对都「有可测影响」但只是极差过线，不是显著或因果，没有给出支持默认 60s 的实证，**维持 60s 并标注未校准**，不宣告任何窗口最优。
**11-04 晚补的四件"可交付性"短板**：托管 Deployment 的就绪/存活探针（省略时默认注入 TCP 就绪探针，`Available` 不再是"进程起来了"的乐观信号）、缩容稳定窗口（压测 run5 抓到的误缩容缺口闭合）、Helm Chart（`helm upgrade --install` 全链路真集群验证）、伸缩决策指标导出（`kubestasis_scaling_decisions_total` 等 4 个指标，"为什么没扩"变成一条 PromQL）。

## 二、体检与验证结果（2026-11-02 实测，11-04 深夜更新）

| 检查项 | 结果 | 实测输出 |
|---|---|---|
| `go build ./...` | ✅ | 通过（Go 1.27.3 本机，module `go 1.22.0`；k8s v0.31.1 / controller-runtime v0.19.0） |
| `go vet ./...` | ✅ | 无输出 |
| `gofmt -l` | ✅ | 无未格式化文件 |
| `go test ./...` | ✅ | **163 个用例**全绿（scaler 66 + controller 20 + healer 35 + webhook 24 + miniinformer 15 + metrics 3，含子测试）；另有 `test/envtest/` 4 条控制循环链路在 CI `envtest` job 用真实 apiserver 跑 |
| 部署链路 | ✅ | Docker Desktop k8s v1.36.1：`kubectl apply` CRD+RBAC+Manager → 控制器 Pod `1/1 Running` |
| 创建资源 | ✅ | `deployment.apps/sample 2/2`、`service/sample ClusterIP 80/TCP`、`endpoints 10.244.0.9,10.244.0.10` |
| 状态真实性 | ✅ | `NAME sample PHASE Stable READY 2 DESIRED 2`；`status.conditions` 出现 `Available=True / Progressing=False` |
| Events | ✅ | `kubectl get events --field-selector reason=KubeStasisReconcile` → `app available: 2/2 replicas ready` |
| 控制器日志 | ✅ | `ERROR` 计数 = 0 |
| CI | ✅ | 6 个 job：`docs`（链接有效性 + 文档一致性：用例数单一事实源、已完成项不得仍标"计划中" + 实验脚本守卫）/ `build`（gofmt+vet+build+test+`-race` + 徽章用例数 = 真实 `--- PASS` 数）/ `envtest`（真实 apiserver 控制循环回归，4 条链路）/ `chart`（helm lint + 双形态渲染 + Chart CRD 与 controller-gen 产物逐字节 diff）/ `e2e` / `image`（多架构 + cosign 签名自验，仅在 e2e 通过后运行）。e2e 覆盖四条链路：**P0**（部署+Available）+ **P3**（webhook 拒 `:latest`、replicas 跟随 minReplicas 默认值）+ **P2**（crash 镜像 → L2→L3 自动回滚 + 防乒乓断言）+ **L2 eviction 回归**（事件写 `evicted` 而非旧实现的 `deleted`、RBAC 两份副本声明 `pods/eviction`、healer 源码无直接 Delete）。11-20 修订：Kubernetes 的 PDB 只保护 Ready Pod，L2 摘除的是未 Ready 的 CrashLoop Pod，eviction 不会被 429 拦截，故不再用「PDB 拒绝」当断言；最新 run 见仓库 Actions 页 |

## 三、三栏表：能力 / 真实状态 / 证据与缺口

状态含义：`✅ 已实现`（有代码且集群验证过）｜`🚧 半成品`（有代码但链路未验证/部分）｜`🗓 规划中`

| 能力 | 真实状态 | 证据与缺口 |
|---|---|---|
| App CRD + 代码生成 | ✅ 已实现 | `config/crd/bases/kubestasis.io_apps.yaml` 由 controller-gen v0.16.5 生成；`zz_generated.deepcopy.go` 已入库 |
| Reconcile（App → Deployment） | ✅ 已实现 | `ensureDeployment` 幂等 CreateOrUpdate + `SetControllerReference`；集群验证 2/2 就绪 |
| Service 自动创建 | ✅ 已实现 | `ensureService`（ClusterIP，port/targetPort 同源）；Endpoints 有 2 个后端 IP |
| 托管资源标签 | ✅ 已实现 | Deployment/Service 均带 `app.kubernetes.io/managed-by=kubestasis`，README 的 `-l` 查询可直接用 |
| Status 真实副本数 | ✅ 已实现 | `CurrentReplicas` 取自 `deploy.Status.ReadyReplicas`，`DesiredReplicas` 取自 spec，两者分离 |
| Status Conditions | ✅ 已实现 | `Available` / `Progressing`，用 `meta.SetStatusCondition` 维护 `LastTransitionTime` 与去重 |
| Kubernetes Events | ✅ 已实现 | `Recorder` 已注入；`KubeStasisScaleUp/Down/Heal/CanaryFailed/Error/Reconcile` 六类 reason；首次可用时发事件 |
| Finalizer 删除时序 | ✅ 已实现 | 添加/移除正确；删前导出审计是未排期的增强项，不在 P0–P4 承诺内 |
| 迟滞带 + 缩容渐进算法 | ✅ 已实现 | 纯函数逻辑完整（含"缩回 minReplicas 不受迟滞约束""`ceil(0.2×current)` 缩不动"两个坑） |
| 冷却窗口 | ✅ 已实现 | `LastScalingAt` 在 decision≠None 时写入；逻辑已被单测覆盖（冷却拦缩容、放行扩容、过期放行） |
| Prometheus 多信号伸缩 | ✅ 已实现 | `internal/scaler/prometheus.go`：QPS（`rate` 换算副本）、P99（`histogram_quantile` 按比例扩）、错误率（超阈值按比例扩，比例可配）；`--prometheus-url`/`--prometheus-window` 注入，不配则休眠。**真实指标源端到端验证**（2026-11-03：集群内真实 Prometheus v2.54.1 按 Pod 抓取 + demoapp 打流 500 QPS → 扩 1→5，停流后渐进缩 5→1，全程 Events 留痕，实录见 [docs/demo/01-scaling.md](demo/01-scaling.md)） |
| AI 推理弹性信号 | ✅ 已实现，✅ 已实测（两轮） | 同一 `MetricsSource` 接口下的三个新信号：`QueueDepth`（队列深度换算副本，同 QPS 型）、`TTFT`（首 token 延迟超阈值按比例扩）、`KVCacheUsage`（KV cache 占用率超阈值按比例扩）；默认 vLLM 指标名，`WithQuery` 可换 SGLang/TGI。**真集群验证（2026-11-20，腾讯云 T4 单卡 + 真实 vLLM 0.34 + 本地 K8s）**：QueueDepth 到 244、TTFT p95 到 76s，两条信号越线 → `ScaleUp: 1 -> 3`；撤负载后按稳定窗口 `ScaleDown: 3 -> 2 -> 1`，单步不连跳。同日补跑用单信号隔离让 `KVCacheUsage` 峰值到 1.000、越过 0.85 并独立触发 `ScaleUp: 1 -> 2 -> 3`（见 [实录 §6](benchmark/vllm-inference-run-2026-11-20.md)）；三条信号至此**各自**在真指标上越线过、都触发过决策，但不是同一轮负载里同时越线。**边界：n=1，不做统计推断；扩出的副本是装饰对象、不承接推理流量，只证明"三信号在真指标上触发过决策"，不能写端到端弹性或"扩容改善延迟"**。实录见 [docs/benchmark/vllm-inference-run-2026-11-20.md](benchmark/vllm-inference-run-2026-11-20.md) |
| 故障识别（CrashLoop / OOM / 高频重启） | ✅ 已实现 | `Inspect` 按 Pod 标签列出实例，读 `containerStatuses[].state.waiting.reason` / `lastState.terminated.reason` / restartCount 兜底；有意忽略"别的 App 的 Pod"与"正在删除的 Pod"。**真集群验证**：crash 镜像发布后 ~2.5min 识别并动作 |
| 分级自愈 L1→L2→L3 | ✅ 已实现 | 省略 `spec.health` 时不做自愈，Inspect 仍可记录故障证据（12-08 补回归）；L1 扩容 20%（受 maxReplicas 钳制）/ L2 删除不健康 Pod / L3 从 ReplicaSet 修订历史回滚镜像（改 App.spec，声明式收敛）。升级路径由 `status.lastHealLevel/lastHealAt` 驱动：冷却期内复发才升级；已到 L3 还在坏则进入观察。**真集群验证**：L2 摘除 → 复发 → 自动升 L3 → 回滚 → 2/2 恢复 |
| 金丝雀观察 + 自动回滚 | ✅ 已实现 | 镜像变更写入 `status.lastImageChangeAt` 开窗；窗口内 `ErrSource.ErrorRate` 超阈值即回滚并关窗（防回滚死循环）。**真集群验证**：50% 错误率版本发布后 ~20s 自动回滚，`status.rollbackRevision=1` |
| 冲突自愈的写路径 | ✅ 已实现 | 11.03 评审指出 L3 回滚撞过 `the object has been modified`：healer/scaler 全部 spec 写路径改 `RetryOnConflict + Merge Patch`（每次重试重新 Get 最新对象重算）；控制器层 conflict 静默退避不再发 Warning 事件。拦截器注入冲突的单测覆盖 |
| 策略参数 CRD 可配 | ✅ 已实现 | 11.03 评审指出魔法数字硬编码：L1 扩容比例（`health.scaleUpPercent`）、高频重启阈值（`health.restartThreshold`）、缩容步长（`scaling.scaleDownStepPercent`）、迟滞带（`scaling.hysteresisPercent`）、错误率扩容比例（`scaling.errorRateScaleUpPercent`）全部入 CRD 带默认值；旧对象零值回退原默认，行为兼容 |
| Admission Webhook | ✅ 已实现 | `internal/webhook/`：Mutating（replicas 跟随 minReplicas 的跨字段默认）+ Validating（禁 latest/无 tag 镜像、min≤max、replicas 落区间、指标 target 按类型可解析、同类型不重复、金丝雀阈值与窗口下限；聚合报错一次列全）。`make deploy-webhook`：overlay + `hack/webhook-certs.sh` 自签证书 + caBundle 注入，不依赖 cert-manager。**CI e2e 负向用例**：`:latest` 被拒、默认值注入生效 |
| mini-Informer | ✅ 已实现 | `pkg/miniinformer/`：手写 ListWatch → DeltaFIFO（按键压缩去重）→ Store → Handler + 控制器侧 WorkQueue（幂等+不漏），泛型实现约 400 行，11 个用例含断线重列；与 client-go 的取舍差异逐条写在包注释与 [README](../pkg/miniinformer/README.md) |
| 镜像签名与准入策略 | ✅ cosign 已实现；🚧 Kyverno 策略未实测 | CI image job 用 cosign keyless 签 GHCR digest（GitHub OIDC → Fulcio → Rekor）并签完自验；`policies/kyverno-kubestasis.yaml` 已入库（禁 latest/无 tag + kubestasis-system 强制验签），但 CI 无 Kyverno job、尚未在集群验证，不能算已实现能力 |
| 就绪/存活探针 | ✅ 已实现 | `spec.readiness` / `spec.liveness`（`HTTPGet`/`TCPSocket`，path/period/timeout/initialDelay/failureThreshold 可配）。**readiness 省略时默认注入 TCPSocket 探针（端口取 spec.port）**——托管应用默认具备"端口能连上才算就绪"的语义；liveness 只在显式声明时注入（存活探针杀进程的代价比就绪探针高，不敢默认猜）。webhook 校验 HTTP path 必须以 `/` 开头、TCP 配 path 只警告不阻断。真集群验证：显式 HTTPGet 注入正确、Pod Ready、无 Unhealthy 事件 |
| 缩容稳定窗口 | ✅ 已实现 | `scaling.scaleDownStabilizationSeconds`（默认 60s，0 关闭）+ `status.belowTargetSince`：信号需持续低于目标满窗口才允许缩容，任一信号高于目标的采样立即重置计时。补的是压测 run5 抓到的误缩容缺口（突发起点 4→3→13s 又扩回 5）。真集群验证：3 副本零流量下，窗口期内纹丝不动，到点后**单步** 3→2（这一轮没连跳；run4 的连跳归因未证实，D2a 11 轮与 pilot 3 轮都没复现，见 [d2a-results.md](benchmark/d2a-results.md)） |
| 伸缩决策指标导出 | ✅ 已实现 | `internal/metrics/`：`kubestasis_scaling_decisions_total{namespace,app,action,reason}`（reason 用固定枚举 ReasonCode，不是自由文本——防 label 基数爆炸）+ `desired/current/signal_replicas` 三个 gauge；App 删除时 `Forget` 清理防残留。真集群验证：4 个指标全部出现在 `/metrics` 端点，含一条 `ScaleDown` 决策记录 |
| Helm Chart | ✅ 已实现 | `charts/kubestasis`（0.1.1）：CRD 放 `crds/`、SA/RBAC/Deployment/metrics Service/webhook 全模板化；webhook 证书二选一——默认 `helm genSelfSignedCert` 渲染期生成（零外部依赖），或 `--set webhook.certManager.enabled=true` 走 cert-manager；`helm lint` + `template` + server-side dry-run + 真集群 `upgrade --install`（p9 镜像）+ 滚动升级全部验证。注意事项与 values 说明见 [charts/kubestasis/README.md](../charts/kubestasis/README.md) |
| 单元测试 | ✅ 163 用例 | scaler 66 + controller 20 + healer 35 + webhook 24 + miniinformer 15 + metrics 3（用 `--- PASS` 行数按包实测，和 §二 同一口径） |
| envtest 集成测试 | ✅ 4 条链路 | `test/envtest/`：进程内起真实 etcd + apiserver，验 watch → enqueue → Reconcile → status 回写 的闭环——创建（Deployment/Service/ownerRef/finalizer/DesiredReplicas）、就绪回写（代写 Deployment.status → App Available=True）、删除放闸、副本漂移拉回。CI 有独立 `envtest` job；本地无二进制时自动 Skip（`KUBESTASIS_REQUIRE_ENVTEST=1` 强制失败） |
| Grafana 面板 | ✅ 已实现 | `deploy/monitoring/grafana/`：4 行 16 格（概览 → 决策 → 信号与窗口 → 控制器健康/运行时），变量按 App 命名空间/App 过滤；`kustomization.yaml` 打成带 `grafana_dashboard: "1"` 的 ConfigMap 供 sidecar 自动发现。**真集群验证**：kind + 真 Prometheus 抓控制器 metrics，跑出一次完整的 2→1（稳定窗口挡了 5 轮 stabilizing）→2；截图 [docs/assets/grafana-dashboard.png](assets/grafana-dashboard.png)，读图指南见 [deploy/monitoring/README.md](../deploy/monitoring/README.md) |
| 压测与 HPA 对比表 | ✅ 已完成（含重复实验） | v1（2026-11-04）：单次对照入库 `data.csv`，报告 [hpa-vs-kubestasis.md](benchmark/hpa-vs-kubestasis.md)。D2a（2026-12-03）：10 轮串行 ABBA + 1 备用轮入库 `docs/benchmark/d2a/`（每轮长表 CSV + meta 含 controller digest/commit），判废机器判（1 轮废：基线污染，规则 #4），结果 [d2a-results.md](benchmark/d2a-results.md)——H1 未站住、5/5 配对差为正，主结论降级改写 |

## 四、11.02 夜这一轮改了什么（P0 收尾）

**脚手架与构建**

1. 建立 `go.mod` / `go.sum`（k8s.io/api|apimachinery|client-go v0.31.1，controller-runtime v0.19.0）
2. 补 `api/v1alpha1/groupversion_info.go`（GVK/Scheme 注册）与 `zz_generated.deepcopy.go`
3. 生成 `config/crd/bases/`、`config/rbac/role.yaml`；手写 `config/manager/manager.yaml`（含 Namespace、非 root、只读根文件系统、探针）、`config/default/kustomization.yaml`
4. `make deploy` 改为 `kubectl kustomize config/default | sed 's|IMG_PLACEHOLDER|$(IMG)|' | kubectl apply -f -`，不依赖外部 kustomize 二进制
5. `Makefile` 的 controller-gen 调用改为显式包路径（`./...` 在 Go 1.22+ 下对 v0.16.5 会报 `no Go files`）
6. `Dockerfile`：删掉指向不存在目录的 `COPY pkg/`，`# syntax` 指令置顶，新增 `GOPROXY` / `RUNTIME_IMAGE` 两个 build-arg（国内可达性）
7. 全仓统一 LF 行尾 + `.gitattributes`（原先 CRLF 导致 `gofmt -l` 永远报脏）

**控制器代码**

8. `cmd/main.go`：修掉非法的 `Metrics: ctrl.Options{}.Metrics`（改 `metricsserver.Options`）；注入 `Healer`、`Recorder`（原先 `r.Healer` 是 nil，只是碰巧没 panic）
9. 新增 `ensureService`，并把 `Owns(&corev1.Service{})` 加入 `SetupWithManager`
10. `updateStatus` 用 Deployment 真实状态回写，补 `DesiredReplicas` / `ObservedGeneration`；新增 `Available` / `Progressing` Conditions
11. `emitEvent` 接 `Recorder`；首次 `Available=True` 时发 `KubeStasisReconcile` 事件
12. `scaler.Apply` 去掉 `interface{}` 占位，改为**声明式回写 `spec.replicas`**（不直接改 Deployment，避免与 `ensureDeployment` 打架）
13. `scaler.Decide` 在无指标源时明确返回 `no metrics source configured (P1)`，不再用"当前副本数"冒充信号

**发现的原有缺陷（已修）**

14. `+kubebuilder:default={}` 打在 `Scaling` / `Health` / `Canary` 结构体上会生成非法 CRD（`default: {}` 缺少必填子字段），导致 `kubectl apply` CRD 直接被拒 —— 改为字段级 default + `+optional`
15. `status.currentReplicas` 若设为 required，值为 0 时 merge patch 不带该字段会报 `Required value` —— 保持 optional
16. **11.03 新发现**：`Scaling`/`Health` 原为值类型 + `omitempty`——Go 的 `omitempty` 对结构体不生效，控制器回写对象（如加 finalizer）时会把省略的 `health` 序列化成 `{"strategy":""}`，被 CRD 的 enum 校验拒绝 → **省略 spec.health 的任何 App 都会在第一轮 Reconcile 无限报错**（样例 CR 恰好写了全字段所以 P0 没暴露）。修复：改 `*ScalingPolicy` / `*HealthPolicy` 指针，并加了序列化回归测试（`TestAppSpec_OmitsNilPolicies`）

**CI**

16. 重写 `.github/workflows/ci.yml`：条件判断从 job 级 `if` 移到 step 级（原写法使整份 workflow 校验失败，一个 job 都没创建过）；新增 `build`（gofmt/vet/build/test）与真实 `e2e`（kind + 构建镜像 + `make deploy` + `kubectl wait --for=condition=Available` + 校验 events）
17. 首次跑通全绿：4/4 job success，徽章由红转绿

## 五、已知噪音（不阻塞，待优化）

- ~~写路径偶发 `the object has been modified` conflict~~：**已修复**（2026-11-03 晚）——healer/scaler 的 spec 写路径全部改为 `RetryOnConflict + Merge Patch`，控制器层 conflict 静默退避不再发 Warning 事件。
- `ensureDeployment` 的 CreateOrUpdate 仍可能与 Deployment controller 的 status 写入竞争：已不报错（conflict 静默重试），但极端并发下会多一轮 Reconcile，属可接受成本。

## 六、环境备忘（下次别再踩）

| 现象 | 处理 |
|---|---|
| `git clone` 报 `CRYPT_E_NO_REVOCATION_CHECK` | `GIT_SSL_NO_VERIFY=1 git clone ...`；curl 加 `--ssl-no-revoke` |
| `proxy.golang.org` 连接被重置/502 | `go env -w GOPROXY=https://goproxy.cn,direct` |
| `docker build` 拉不到 `gcr.io/distroless/*` | `--build-arg RUNTIME_IMAGE=m.daocloud.io/gcr.io/distroless/static-debian12:nonroot` |
| `docker build` 内 `go mod download` 卡住 | `--build-arg GOPROXY=https://goproxy.cn,direct` |
| 本机没有 `make` | 直接跑 Makefile 里的等价命令；CI（Linux）里 `make` 正常 |
| 同 tag 重新构建后集群仍跑旧镜像 | 换 tag（`e2e2`/`e2e3`）或 `imagePullPolicy: Always`；containerd 会缓存同名 tag |
| Docker Desktop 集群拉 `nginx:1.27-alpine` 报 registry-mirror 500 | 先在本机 `docker pull` 预热镜像，再让集群重试 |

## 七、已知不解决的问题（主动画边界）

下面是明确知道、短期不打算解决的问题。不是遗漏，是取舍。

| 问题 | 为什么现在不解决 | 真要解决需要什么 |
|---|---|---|
| **有状态应用的存储编排**（PD 分离、主从选举、PVC 生命周期） | KubeStasis 管的是无状态工作负载；有状态编排是另一套知识体系（StatefulSet 语义、卷拓扑、数据迁移），硬塞进来会让主链路不扎实 | 单独设计 StatefulApp CRD；或直接集成 Operator 生态里成熟的方案（如 TiDB Operator、CloudNativePG） |
| **多集群 / 跨集群联邦** | 涉及跨集群服务发现、状态同步、冲突消解，是独立课题；单集群链路还没被真实流量打磨过 | 至少要先有 metrics 聚合层与全局调度器；基于 Karmada/ClusterAPI 做上层编排比自研更现实 |
| **无侵入指标采集（eBPF）** | 需要内核态开发、节点特权与版本兼容矩阵；收益是省掉应用埋点，但本项目假定应用暴露 Prometheus 指标 | 用 Pixie/eBPF exporter 作为 MetricsSource 的另一种实现即可，不必自研 |
| **真正的流量切分式金丝雀**（按权重引流） | 现在做的是"发布后观察错误率，超阈值回滚"——观察真实流量，不做权重控制。名字叫 canary，但不是流量治理 | 引入 Gateway API / Istio 的权重路由；Webhook 侧还要管 VirtualService 生命周期 |
| ~~控制面高可用~~ | **已解决（11-25）**：chart 在 `replicaCount>1` 时自动补 PDB（`minAvailable: 1`）与软反亲和，真集群（v1.36.1）实测双副本选主、两次击杀 leader 接管 18s/17s、切换期间 ScaleUp 决策 4 次且副本峰值 2，见 [ha-verification.md](ha-verification.md)。残余（12-12 更新）：[node-failure-drill.md](drill/node-failure-drill.md) 在三节点 kubeadm 上补了网络分区/进程冻结下的选主语义、节点级故障下的工作负载行为、多节点反亲和真实分散三格，其中 D2/D5 两轮因注入边界按判定线记为异常、S3b 补齐分区；webhook 双副本准入仍不覆盖 | —— |
| ~~决策可观测性的最后一公里（Grafana 面板）~~ | **已解决**（11-04 深夜，`92c277c`，见 §三）。残余：面板只做单集群单数据源，没有多集群聚合 | —— |
| ~~envtest 级别的控制循环回归~~ | **已解决**（11-04 深夜，`52b3c70`，见 §三）。残余：envtest 没覆盖 webhook 联动与 status 子资源的并发写竞争 | —— |
| **升级/迁移路径**（CRD 版本演进、v1alpha1 → v1beta1） | 还没有真实用户，谈 conversion webhook 为时过早 | 定义 v1beta1 + conversion webhook + 存储版本迁移演练 |
| **安全加固的完整闭环**（NetworkPolicy、seccomp、RBAC 最小化审计） | 已有非 root、只读根文件系统、镜像签名校验；但没有逐条做 CIS Benchmark 对照 | 用 kube-bench / Kubescape 扫一遍，按报告逐项修 |
| ~~压测结论的普适性~~ | **已解决一半（12-03）**：重复实验已跑（D2a，串行 10+1 轮，每臂 σ ≤ 0.9 副本-分钟，v1 的跨轮噪声被压掉），但结论**反转**——H1 未站住，见 [d2a-results.md](benchmark/d2a-results.md)。剩余边界不变：单节点、单应用、CPU 忙等模拟，多节点/混部/真实流量回放仍未做 | 再谈多节点、多应用混部、真实业务流量回放 |
| **缩容稳定窗口的默认值没经过大样本校准** | 窗口机制已实现（`scaleDownStabilizationSeconds` 默认 60s + `belowTargetSince`），但 60s 这个数只在单节点单应用口径下验证过——它挡住了 run5 那种"突发起点"误缩容。若现在重跑，回到 1 副本会比报告里的 65s 再慢约一个窗口（约 60s，稳定窗口的代价） | **12-06 扫描完毕但未解决**：[stabilization-sweep-results.md](benchmark/stabilization-sweep-results.md) 跑了 5 档 × 5 轮共 28 轮，副本-分钟随窗口单调上升、失败数不单调且被零膨胀主导，两项机械比对都「有可测影响」但都不是显著/因果，没找到支持 60s 的实证。维持 60s 并标注未校准，不挑任何窗口最优。真实流量回放仍属普适性边界，未做 |



## 八、下一步（11.05 起）

1. ~~P1 指标源~~ / ~~P2 自愈~~ / ~~P3 Webhook~~ / ~~P4 mini-Informer~~ / ~~压测对比~~：**全部完成**（2026-11-03 ~ 11-04）
2. ~~Helm Chart~~ / ~~决策指标导出~~ / ~~就绪探针~~ / ~~缩容稳定窗口~~：**11-04 晚完成**
3. ~~envtest 集成测试~~ / ~~Grafana 面板~~：**11-04 深夜完成**
4. 剩下的硬骨头：
   - ~~压测扩项~~：**12-03 完成**（D2a 10+1 轮，结果 [d2a-results.md](benchmark/d2a-results.md)；G3 未触发立项条件：误缩容 0 次；KEDA（D2b）按协议 §9 不立项——H1 未站住则无对照对象）
5. 可选增强（不承诺）：Kyverno 策略进 CI kind 集群实测、CRD v1beta1 + conversion

## 九、每日勾选

| 完成日 | 事项 | 状态变化 |
|---|---|---|
| 2026-11-02 | 体检 + STATUS/README 账本 | 建立基线，暴露红线 |
| 2026-11-02 夜 | P0 收尾（脚手架、Service、Status/Conditions、Events、CI） | 链路跑通：CR → Deploy+Service → Available |
| 2026-11-03 | P1 指标源 + 31 个单测 + 真集群端到端验证 + 仓库描述/topics + GitHub 主页 README | 伸缩引擎从"休眠"到"集群验证过"；0 测试 → 31 用例；修掉 omitempty 结构体序列化 bug |
| 2026-11-03 下午 | P1 真实指标源演示（真 Prometheus + 打流）+ P2 自愈引擎落地 + 26 个 healer 用例 | P1/P2 从"未验证"到"真集群跑通"；31 → 57 用例；踩到并修复"静态 Service 抓取导致 counter 非单调"的指标坑 |
| 2026-11-03 晚 | P3 Webhook + P4 mini-Informer + 评审三连修复（冲突写路径/魔法数字可配/CI 覆盖 P2）+ AI 推理信号 + cosign/Kyverno + 更名 KubeStasis | 57 → 103 用例；P0–P4 全闭环；真集群复现并修掉两个新坑（见下） |
| 2026-11-04 | 对照压测（HPA vs KubeStasis）+ CRD resources/env 透传 + webhook 校验配套 | 五轮压测，前四轮全部被自己推翻（详见压测报告）；修复渐进缩容跨步竞态（status 先于 spec 写入）；报告与原始 CSV 入库；103 → 113 用例 |
| 2026-11-04 晚 | 就绪/存活探针 + 缩容稳定窗口 + Helm Chart + 决策指标导出 | 113 → 137 用例；`Available` 语义修正（有真探针了）；run5 误缩容缺口闭合；`helm upgrade --install` 真集群验证（含滚动升级 p8→p9）；踩到"kustomize 与 Helm 双装导致两套 webhook 打架"的坑（见下） |
| 2026-11-04 深夜 | envtest 控制循环回归落地（原计划第 3 周，提前完成） | 新增 `test/envtest/` 4 条链路 + CI 独立 `envtest` job（5 → 6 job）；P0 最后一个未勾项清零 |
| 2026-11-04 深夜 | Grafana 面板 + 录制规则两处真 bug 修复 | 面板 4 行 16 格真集群截出入库；修 `alerts:` 写在 rules 数组外（PrometheusRule schema 会静默剪掉，告警从未生效）、比例规则无序列时显示 No data（改零填充）；chart ServiceMonitor 补 `honorLabels: true`（否则决策指标的 App 命名空间被目标标签覆盖，面板按 App 过滤全空） |
| 2026-11-05 | 压测报告降级口径 + 方差预检 + 账本回删 + README 定位段 + v0.1.0 tag | 报告加版本声明（数据采集于稳定窗口实现前）；"快 1.7 倍"降级为单次观察（HPA 侧三轮准重复 σ≈8.2s，组间差仅 2.1σ），副本-分钟（≈6σ）提为主结论；`variance-precheck.md` + 复算脚本入库；STATUS §七/§八 回删已解决项（Grafana/envtest）、修正两处因果与日期；README 新增"什么时候该用/不该用"（承认 KEDA+Rollouts+Kyverno 组合更省事）；打 `v0.1.0` |
| 2026-11-05 下午 | 决策函数纯化（复查第 4 条） | `Decide()` 不再改 `Engine.nowFunc`（删字段，时钟改为调用参数）也不再改 `app.Status.BelowTargetSince`（改为 `Decision.BelowTarget` 三态建议，由控制器落盘）；新增 `TestDecide_DoesNotMutateInput` 与并发用例，把"纯函数可测"的承诺钉成测试 |
| 2026-11-05 傍晚 | 文档一致性门（复查："文档内部不一致"） | 修 README 开发节的 113（漏改为 139）、DESIGN 三处 envtest 仍标"计划中"、G4 补"不做按权重引流"；新增 `hack/doc_consistency.py` + docs job 门——用例数以徽章为单一事实源（历史演进行豁免）、产物已存在就不许再声称未做。人工核对漏过一次，改成机器查 |
| 2026-11-18 | 首页重排 + 代码分工表 + 评审口径澄清 + 本文件日期修正 | README 首屏改成"它干什么 / 三行能力 / 三条命令 / 一个最稳的数"，证据表下移；23s vs 40s 从 README 撤走只留报告（n=1，HPA 侧 σ≈8s，够不上结论）；新增"代码和文档是怎么分工的"模块表；文中 8 处"外部评审"统一改成"复查"；顶部日期从 11-04 晚改为实际值（原值落后两个工作段，属账本自己贴错日期）；新增 `doc_consistency` 第 4 类检查：顶部日期不得早于台账最大日期 |
| 2026-11-19 | miniinformer 回放与退出修正、`Apply` 去副作用、文档瘦身 | 复查发现五处：重连后的 List 不清掉断线期间被删的 key（Store 留幽灵对象、`DeleteFunc` 不触发）；排队的 `Add` 被 `Sync` 覆盖，`AddFunc` 不触发；consume 卡在 `Pop` 时 done 唤不醒（每断一次线漏一个 goroutine）；List 失败直接退出、断线零间隔重连；`Apply` 偷偷改 `app.Spec.Replicas`。文档侧删掉 6σ 表述、git 历史核验段和重复的严谨说明，分工表八行压到五行；139 → 143 用例 |
| 2026-11-20 | 三个已有缺陷补回归门 + 实验入库 | ①指标全弃权：`Decide` 加 `anySignal` 守卫，全弃权返回 `no_metrics_data` 并保持当前副本（原来 desired 停在 min，六分钟 5→2，事件还写 `load below targets`）；②`hysteresisPercent` 改 `*int32`：`int + omitempty` 会让 webhook 把显式 0 从 patch 里删掉、CRD 默认值再改回 10，"关闭"永远表达不出来；③L2 从 `Delete` 改走 `eviction` 子资源，429 时停手不硬闯，RBAC 补 `pods/eviction`。回归：新增全弃权/部分弃权/零值迟滞三条单测（其中一条旧用例原先把 bug 写成预期"逐步缩回 min"，本次翻转）、healer 加 eviction 调用与 PDB 拦截两条；e2e 加 `minAvailable: 100%` 门，断言事件里出现 disruption budget。`hack/lab` 入库 8 个实验脚本 + `lib.sh` 守卫（命名空间白名单/本地集群限定）+ `make lab`、`make lab-check`，CI docs job 跑守卫检查；实验结果归档 `docs/lab/`；143 → 149 用例 |
| 2026-11-20 | 两轮真实 vLLM 实测（腾讯云 T4 单卡） | 首轮 500 并发压出 QueueDepth 244 / TTFT p95 76s，两条信号越线触发 `ScaleUp: 1 -> 3`，撤载后按稳定窗口 `3 -> 2 -> 1` 单步回落；补跑用单信号隔离（App 只留 `KVCacheUsage=0.85`）+ 256 长 prompt + 唯一前缀破 prefix caching + `ignore_eos`，KV 峰值 1.000 独立触发 `1 -> 2 -> 3`。三条信号**各自**在真指标上越线过、都触发过决策，但不是同一轮负载里同时越线。**边界：n=1，不做统计推断；扩出的副本是装饰对象、不承接推理流量，不是端到端弹性**。实录见 [docs/benchmark/vllm-inference-run-2026-11-20.md](benchmark/vllm-inference-run-2026-11-20.md)，开工清单见 [vllm-inference.md](benchmark/vllm-inference.md) |
| 2026-11-24 | README 删分工表，AI 参与记录改为可核验事实 | 删除 README「代码和文档是怎么分工的」整节（模块分工表与「我逐行改」表述），新建 [docs/ai-collaboration.md](ai-collaboration.md)：按事件记录问题如何暴露、对应提交哈希、原始 CSV 与报告、防回归的门，含 11-20 用例数账实缺口与 e2e PDB 门被真 apiserver 证伪两条；不写「谁写了哪一行」这类无法核验的归因。README 文末保留一行文档索引，台账顶部最后更新同步到 11-24。 |
| 2026-11-24 | lab 归档补全信号弃权守卫的时点说明 | `86ee56f` 的 `anySignal` 守卫修掉了「全信号弃权一路缩到 min」，而 [docs/lab/README.md](lab/README.md) 的「指标全弃权（单元）」「5（集群）」两行与 `hack/lab/README.md` 表格两处描述记录的是修复前（控制器 `kubestasis:p9`）的行为。两份 README 补时点注记：当前为 `ActionNone` / `no_metrics_data`，回归门是 `TestDecide_AllSignalsAbstain_HoldsReplicas` 与 `TestDecide_PartialAbstain_StillScales`，重跑 `TestLabAbstain` 二十四轮恒为 5；历史观测数据一字未改，`exp5.sh` 脚本本身保留原样。 |
| 2026-11-25 | 双副本选主与接管实测通过 | chart 在 `replicaCount>1` 时自动生成 PDB（`minAvailable: 1`）并在未设 `affinity` 时注入软反亲和（`preferred`，单节点集群仍可调度）；CI chart job 与 `make helm-lint` 加渲染断言（单副本不得多出 PDB、双副本必须有、`podDisruptionBudget.enabled=false` 必须生效）。新增 `hack/ha-verify.sh` 与 [ha-verification.md](ha-verification.md)：判定线先写死再采集。`docs/lab/ha-20261125-145018`：3 任 leader 各拿一次 lease，击杀 leader 两次接管 18s/17s（判定线 45s），ScaleUp 决策 4 次与期望一致、副本峰值 2、无任何采样区间两个 Pod 决策计数同时增长；失败的 `ha-20261125-144234` 保留，它暴露的是 H1 判定式与 H2 自相矛盾。残余见 §七 |
| 2026-11-26 | 首页副本-分钟结论补版本限定 | 报告开头早已写明 run5 采于 `565b0fb`（缩容稳定窗口 `1301365` 落地前），README 首屏与证据表却把 −12.5% 当现版本能力挂着。三处补版本限定（首屏、证据表、"实测 vs 原生 HPA"表格上方），`doc_consistency.py` 新增第 5 类检查：README 出现 12.5% 就必须带 `565b0fb`，报告里也必须有同一哈希；D2a 协议与重测数据一字未动 |
| 2026-12-03 | D2a 重复实验执行完毕 | 前置三件套（单臂 benchmark.sh、d2a_analyze.py、适配层验收 `045027c`）入库并推送后开跑：10 轮串行 ABBA + 1 备用轮，controller 为当前 main `de22629`（镜像 sha256 `aba6f3b3…`，`kubestasis-d2a` 单副本，window=5m / heal-cooldown=3m 照抄 run5）。**结果：H1 未站住，k=0/5，5 个配对差全部为正**（KS 副本-分钟均值高 5.0）；被确证的只有误缩容修复（5 个 KS 轮 0 次）。两次执行事故都在 run-04：采集进程被宿主挂起 712s 截断（留证 d2a/incidents/）、重跑后基线污染被规则 #4 判废，补备用 run-11。主报告一句话结论按协议 §7 第二种结局整段改写；README 首屏、证据表、实测表同步；KEDA（D2b）按 §9 不立项，G3 未触发（误缩容 0 < 2） |
| 2026-12-03 | 外部评审后的两处零成本收口 | 主报告 §2 表格去掉 v1 旧数字加粗、§2.1 小标题改中性、顶部结论补"k = 0/5 且 5 个配对差方向一致地与 H1 相反，别读成两边一样"、§4 新增第 8 条"百分比是窗口长度的函数"；README v1 小表去加粗并标为历史机制演示，数字一个没动。失败请求按协议 §5.1 登记项做描述性整理：`d2a_analyze.py` 加 `--failures` 模式（判废沿用 `invalidations`），[d2a-results.md §5](benchmark/d2a-results.md) 新增每轮表与分臂汇总：HPA 五轮失败数 7/9/10/41/15（均值 16.4）、KS 五轮 120/704/112/669/120（均值 345.0），KS 多带 2–3 个尾态副本没换到可靠性；KS 内部 120 与 669/704 两档的副本变更次数相同，机理待定，`meta` 里没有失败时间戳与错误类型。只描述、不做检验、不升格为主结论（协议 §5.4）。`doc_consistency.py`、适配层验收、lab 守卫本地均通过 |
| 2026-12-04 | 失败请求遥测采集链落地（评审 §5 的前置，能力已就绪、尚无真实数据） | `cmd/demoapp/main.go` 的 `-loadgen` 新增逐条 `LOADGEN_FAIL` JSON 事件（RFC3339Nano UTC 时间戳 + 八类互斥错误分类 + HTTP 状态码），并发写 stdout、旧 `loadgen stats` 行原样保留，新增 `cmd/demoapp/main_test.go` 表驱动单测覆盖全部 8 类；`hack/benchmark.sh` 加 `--telemetry` / `--demoapp-image`，轮末把失败事件与 Pod events 落盘并在 meta 登记，**默认路径与 D2a 的 11 轮完全一致**；新增 `hack/d2a_failalign.py`（三路时间对齐到 `started_at`，`--selftest` 合成数据自测挂进 CI docs 门）与 `hack/benchmark/demoapp.Dockerfile`（`v2-telemetry` 可复现构建）。契约见 [failure-telemetry.md](benchmark/failure-telemetry.md)。D2a 的 11 轮不回填、判定线与实验数字一字未动；真实数据要等下一份协议（稳定窗口扫描）先写判定线再跑 |
| 2026-12-04 | 失败请求遥测 pilot 协议入库（首轮采集前） | [telemetry-pilot.md](benchmark/telemetry-pilot.md) 写死 3 轮 KS/HPA/KS、判废沿用 §6 六条并新增 2 条（事件流残缺、负载镜像不符）、控制变量全固定、补轮上限 2 轮；明确**不设判定线、不做检验**（协议 §5.4 已封板），只回答 kind 分布与失败时刻是否集中在缩容窗口。pilot 不是稳定窗口扫描、不扫参数，数据只用来定观测单位与扫描轮数；D2a 11 轮不回填。判定线先于数据，commit 记进结果文档 |
| 2026-12-04 | 失败请求遥测 pilot 执行完毕（3 轮，双峰未解释） | 按 [telemetry-pilot.md](benchmark/telemetry-pilot.md) 跑 P1(ks)/P2(hpa)/P3(ks)，全部 VALID、未补轮，事件数与累计 fail 逐轮相等（195 / 22 / 226），CSV 均 229 行、ts 0→1140。结果见 [telemetry-pilot-results.md](benchmark/telemetry-pilot-results.md)：三轮缩容窗口 ±30s 内合计 1/443 条失败（KS 两轮 0 条），错误类型几乎全是 2s `timeout`，失败集中在启动预热期与突发#1 扩容期；并发现轮末累计 `fail` 含采集窗口前的预热期。D2a 的 112/120/120 与 669/704 双峰未复现也未解释（负载镜像与批次不同，D2a 五轮无事件流可回溯），按协议 §2 不凑结论、不做检验、不回填。下一步先在新协议里写死失败请求的统计段，再定扫描轮数 |
| 2026-12-05 | 稳定窗口扫描协议入库（首轮采集前），统计段与补轮规则定稿 | [stabilization-sweep.md](benchmark/stabilization-sweep.md) 写死 5 水平 0/30/60/120/300、按块交错 18 轮起（上限 28）、HPA 同批 3 轮锚点、判定线（副本-分钟跨水平均值极差 2.0 / 窗口内失败数 20 条）、协议完成度闸门、补轮规则（3 轮起，CV>0.5 补到 5 轮）、9 条判废。G3 触发线从「误缩容 ≥2」改用失败请求：D2a 实测误缩容 0 次而 KS 失败数均值 345.0 / HPA 16.4，原触发线选错指标，D2b 仍不立项。统计段定为 `0 <= t <= duration` 相对 `started_at` 的窗口内失败数，预热期单独列；`d2a_failalign.py --scope` 复算 pilot KS 87/120、CV 0.225（D2a 原口径 0.904），采集起点不改。配套 `benchmark.sh --window`（awk 注入临时清单 + meta 登记，不传时产物格式不变）、`sweep_analyze.py`（分组描述统计 + 9 条判废 + 完成度闸门，`--selftest` 挂 CI docs 门）。判定线先于数据，入库 `9e9c768`；**协议已锁定、尚未采集**；D2a 11 轮、pilot 3 轮与 §4 判定线一字未动 |
| 2026-12-06 | 稳定窗口扫描 28 轮执行完毕，默认 60s 仍标注未校准 | 按 [stabilization-sweep.md](benchmark/stabilization-sweep.md) 跑完 5 档 0/30/60/120/300 各 5 轮 KS + 3 轮 HPA 锚点，判定线先于数据（`9e9c768`）、`git_commit` 全批唯一 `dec9c0b`、28 轮全 VALID、9 条判废零触发；前 3 轮各水平 CV 1.55~1.73 全部 >0.5，按 §8 机械补到 5 轮上限（共 10 轮补轮），补满后 CV 仍 >0.5 也未继续补。结果见 [stabilization-sweep-results.md](benchmark/stabilization-sweep-results.md)：副本-分钟跨水平均值极差 8.98（阈值 2.0）随窗口单调递增，窗口内失败数极差 80.00（阈值 20）不单调、判定线比较的 25 个 KS 轮里 13 轮为 0；全 28 轮窗口内 1483 条失败里 1480 条落在突发#1 扩容期、缩容/空闲段仅 3 条；两项机械比对都记为「有可测影响」，但组内离散远大于组间、失败与缩容窗口机制不对接，按 §4 第三种结局如实报告、不平滑不插值不挑点，**没有给出支持默认 60s 的实证，维持 60s 并标注未校准**，不补 p 值、不做检验、不升格为 KS vs HPA 结论。采集中按协议 §7 规则 7 字面修正 `sweep_analyze.py` #7 对零失败轮（A2）的误判，判定线与已采数据一字未动；另清理 12-03 heredoc 残片污染的文件末尾两行。D2a 11 轮、pilot 3 轮与 §4 判定线一字未动 | 
| 2026-12-07 | controller-runtime PR 讨论后的口径收口：修零值 bug、去双写、降级 run4 归因 | 依据 controller-runtime PR 里 maintainer 对「先写必先到 cache」的质疑，核实到本地真 bug：`scaler.ActionNone = "None"` 而 `statusPatch.decision` 零值 Action 是空串，`"" != "None"` 成立，152/157/163/173/191 五个零值调用点只在 canary 窗口 / 自愈提前返回分支触发，会在这些分支里意外重置冷却起点；正常健康轮走 245 带真实 decision、`ActionNone == "None"` 时 454 的 `!=` 为 false 并不刷新，所以 43 轮采集期间冷却起点只在伸缩轮被写；同时 pre-write（223-228）与原 `updateStatus`（453-457）对同一字段双写、两次 `metav1.Now()`。改法：删 `statusPatch.decision` 字段与 453-457 二次写入，冷却起点只由 pre-write 负责，`MergeFrom(app.DeepCopy())` 基线已带该值、patch diff 不再覆盖；245 调用点去掉参数、清理孤儿 `scalerNoopDecision`；补两条 fake client 测试（非伸缩路径不刷新、伸缩路径一轮只写一次），并做反向验证：注入旧写入后两条同时 FAIL、恢复后全绿。两处失实注释同步：pre-write 注释改「防御性保留、run4 归因未证实、无对照实验」，failOn 注释改「status patch 用不带 rv 的 MergeFrom 不返回 conflict，会撞的是 ensureDeployment/ensureService 的 CreateOrUpdate」。文档口径统一降级「观察到 3→2→1 连跳，归因未证实，重复实验未复现」：DESIGN.md、hpa-vs-kubestasis.md、README.md 首屏、ai-collaboration.md、variance-precheck.md（顶部加注记）、STATUS.md §三表格/§六踩坑/顶部均已改；**11-04 台账行「修复渐进缩容跨步竞态」是当时的判断，按 append-only 保留原文、在本行更正**；lab/README.md 的 lab 实测观察与 vllm 实录里无关的 informer 竞态不动。按图里的边界，`MergeFromWithOptimisticLock` 未顺手加（会改变行为、需真集群验证，单独一轮）。新增两条单测后按 CI build 门口径把徽章与 5 处声明 149 → 151、STATUS 分解 controller 16 → 18（真实 `--- PASS` 151）。**同日更正**：上一轮把后果写成「每轮刷新、`inCooldown` 一直挡缩容、缩容被无限期挡住」，说大了。复核 dec9c0b 代码与采集清单：5 个零值调用点全在 canary / unhealthy 提前返回分支，`arm-ks.yaml` 未启用 canary、pod-events 里的 `Unhealthy` 只是 kubelet readiness probe，S0-1 副本序列 1→2→3→4→5→4→3→2 缩容正常发生，反证冷却起点没被无限重置；CRD `cooldownSeconds` default=120，伸缩轮 pre-write 与 `updateStatus` 双写的两次 `now` 相差同一轮内几十毫秒，对判定可忽略。结论：bug 真实存在且该修，但对 43 轮采集的副本轨迹、副本-分钟、失败请求数机制上无影响，数据不因本次修复失效；历史数据仍绑定各自 `git_commit` / `controller_image_id`，若要描述 `7d55794` 之后的行为需重新采样。测试注释同步更正。D2a 11 轮、pilot 3 轮、扫描 28 轮的原始数据、meta 里的 `git_commit` 与各自判定线一字未动、不回填 |
| 2026-12-08 | README/主页复查收口：修 health 省略契约，文档与代码对齐 | 控制器原先无论是否配置 `health` 都会 Inspect，并在故障时进入 Healing、调用 Apply；引擎层也没有禁用守卫。现在控制器在 `health == nil` 时跳过自愈分支、继续走伸缩，引擎 Apply 对 `health == nil` 与 observability-only 双重兜底；Inspect 保持只读证据。新增控制器端到端 fake client 回归、L1/L2/L3 三种动作的零写入回归，以及 Inspect 证据回归。文档修正：准入实际是独立 Webhook Server，不参与 Reconcile；六种信号按 API 枚举更正；Helm 示例不再推荐 latest；Kyverno 标为策略文件已入库但未集群实测；D2a 对外表述绑定 meta 中的 `de22629`，稳定窗口扫描仍绑定 `dec9c0b`。历史产物、判定线与实验结论一字未动 |
| 2026-12-11 | 补实验口径取舍与复现入口 | README 设计权衡新增四问：D2a 为何 10 轮串行 ABBA 加单侧精确符号检验、次指标与扫描为何不做检验不补 p 值、扫出「有可测影响」为何仍维持 60s 并标未校准、v1 的 −12.5% 为何主动降级。事实全部取自既有协议与结果文档。新增 [benchmark/repro.md](benchmark/repro.md)，把只读复算（`benchmark_report.py` / `d2a_analyze.py` / `d2a_acceptance.py` / `d2a_failalign.py` / `sweep_analyze.py`）、重新采集一轮的前置条件与命令、破坏性操作、以及 ha 验证与 v1 报告里踩过的坑收在同一处；同时指出 v1 报告 §5 的旧复现命令随单臂改造已失效，核对 v1 数字应走只读复算。README「口径、原始 CSV、复现脚本」一行改为指向 repro.md；CI docs 门把 repro.md 列进必需文档。复算、自测与文档守卫命令本地实测通过。实验数据、meta、判定线与结论一字未动，未开新实验 |
| 2026-12-12 | 三节点故障演练判定线入库（首轮采集前） | 腾讯云 CVM 用 kubeadm 起 1 control-plane + 2 worker（v1.36.8 / containerd 2.2.1 / flannel），controller 镜像用与 HEAD `b319dbc` 绑定的 GHCR tag，不额外构建。新增 [drill/node-failure-drill.md](drill/node-failure-drill.md)：把 `ha-verification.md` §六 覆盖不到的节点级容灾、反亲和真实分散、SIGSTOP 冻结 leader、网络分区，加上 standby 决策计数全 0 的副作用，定成 D1–D7 七个观察项；判定口径全部沿用已跑通过的 H2 45s / H3 决策计数器 / H4 收敛，不另立标准，也不做检验不补 p 值。明确不参与 D2a 与稳定窗口扫描判定、不改它们的判定线、不动 `docs/benchmark/` 下产物与结论；App 沿用 `hack/ha-verify.sh` 配置（`cooldownSeconds=0`、稳定窗口 0、不配 `health`），因此冷却/稳定窗口/自愈分级这轮不观察。判定线以不含结果的版本先提交，采集后补结果节，提交顺序可核。CI docs 门把该页列进必需文档。未开新实验口径，未碰任何历史数据 |
| 2026-12-12 | 三节点故障演练执行完毕 | 判定线 `8d15283` 早于两批采集；镜像 config digest `sha256:f69caed54…` 与两个 manager Pod 的 `imageID` 一致。主窗口 720s（621 个 1s 点 / 272 个决策区间）、S3b 补跑 240s（206 点 / 94 区间），采样最大间隔 1.31s，§五 五条判废零触发。结果见 [drill/node-failure-drill.md §八](drill/node-failure-drill.md)，产物与复算脚本在 `docs/drill/artifacts/`：D1 双副本分散在两个 worker（补 §六-3）；D3 两批共 366 个区间里两个 Pod 决策计数同时增长 0 次、`spec.replicas` 恒为 2、峰值 2；D4 SIGSTOP 冻结 leader 后 20s 接管（判定线 45s），日志 `successfully acquired lease` 与采样变化点同秒；S3b 把分区规则下到 `FORWARD` 链后 21s 接管，被隔离 leader 日志有 `dial tcp 10.96.0.1:443: i/o timeout` 直接证据，恢复后没有双 leader、旧 leader 没抢回；D6 每次恢复后收敛到 2/2 `Stable`；D7 standby 计数全 0 的副作用复现，且事件只有 3 条 `ScaleUp` 而计数器是 4 次，再次印证事件聚合坑。D2 与 D5 按判定线如实记异常：S1 停 containerd 没终止容器进程、S3 的 `OUTPUT` 链拦不到 Pod 流量，两次 leader 的决策计数都持续增长、续约没停，属注入手段边界而非接管失败，成因单列且判定线未改；S3b 在不改 D5 口径的前提下补齐。App 全程 `Stable`、未进 `Healing`，与省略 `health` 的契约一致。只描述、不做检验、不补 p 值、不宣称因果，D2a 与稳定窗口扫描的产物、meta、判定线与结论一字未动 |
| 2026-12-12 | 演练产物脱敏与采集脚本兜底 | 外部评审指出 `docs/drill/artifacts/drill_run.py` 把三台 CVM 的公网 IP 写进公开仓库，`injections.txt` 也带 `ip=`。按可采纳的部分处理：`CP` 改读 `DRILL_CP`、`NODE_IP` 改读 `DRILL_NODES`（hostname → 公网 IP 的 JSON 字典），`DRILL_SSH_KEY` 沿用原有环境变量；编排脚本不再向日志输出 `ip=`，两批 `injections.txt` 的 IP 值替换为 `[redacted]`，节点名与 UTC 时刻不变；`collect.sh` 的 `pods` 列加 `|| pods="?"` 兜底（脚本顶部本就有 `set -uo pipefail`，但没 `set -e`，命令替换失败仍会记 0）。[drill/node-failure-drill.md §8.5](drill/node-failure-drill.md) 注明脚本已脱敏、不再是采集时运行的原始版本，并写明按环境注入的三个变量。判定线 `8d15283`、两批 CSV、meta、D1–D7 结论与 §8.4 边界一字未动；脱敏只替换 IP 字面量，注入逻辑与所有 CSV 数值未改，未改 git 历史、未补重复轮次 |
| 2026-12-13 | 三节点演练后的三处口径收口 + 语义矛盾入门 | 外部评审指出 README「不要用它的情况」仍写「网络分区下的脑裂、节点级容灾、多节点反亲和都没验证」，而 12-12 演练已补前三条、同一份 README 的阅读清单也挂了链接，CI docs 门只查链接有效性，查不出语义矛盾。核到同类过时表述共三处（README :53、本文件 §七、`ai-collaboration.md`「不写什么」），统一改成按 [node-failure-drill.md §8.4](drill/node-failure-drill.md) 的实际结论：三格已观察、D2/D5 两轮因注入边界按判定线记为异常、S3b 补齐分区、Webhook 双副本准入仍不覆盖；准入 `failurePolicy=Fail` 且证书自签、Prometheus 单点、CRD 只有 v1alpha1 无 conversion 等仍成立的残余原样保留，不把演练读成「全绿」。`hack/doc_consistency.py` 第 2 类 REALITY 加三条断言（演练产物在就不许再说这三项没验证），并做反向验证：注入旧文案门在 README:53 报红、恢复后转绿。判定线 `8d15283`、两批 CSV、meta、D1–D7 结论、§8.4 边界与 `docs/benchmark/` 一字未动，未开新实验 |

| 2026-12-19 | 外部评审两条代码问题：回滚选错 RS、读 Pod 失败静默跳过自愈 | ①`Rollback` 原先只按 namespace + `app` 标签查 RS 再按 revision 取最大，没有 owner 校验；同命名空间别的 Deployment 用了相同标签时其 RS 会进候选，把 `app.Spec.Image` 写成别人的镜像（L3 升级与金丝雀回滚两条写路径都受影响）。新增 `ownedByDeployment`（`metav1.GetControllerOf` 按 Kind + Name 比对，同命名空间 Deployment 名唯一，不必伪造 UID），所有 RS fixture 补 `OwnerReferences`，新增带相同标签、revision 更大的无关 RS 回归。②`Inspect` 注释说"错误交给日志"，实际签名只返回 `Report`、错误被丢掉，控制器继续走伸缩与 `updateStatus`，而 `SetupWithManager` 没有 `RequeueAfter` / `SyncPeriod` / Pod watch，短暂 API 故障这一轮自愈被静默跳过。`Report` 加 `Err error`，控制器在 `Inspect` 后 `failOn`（发 Warning 事件 + 返回 error，controller-runtime 指数退避），补 healer 读失败与控制器 requeue 两条回归。反向验证：去掉 owner 校验后新用例抓到 `revision = 9, want 2`，去掉 Err 回传后两条同时 FAIL，恢复后全绿。用例数 160 → 163（controller 19 → 20、healer 33 → 35），徽章、README/DESIGN/STATUS 五处声明与 CI build 门口径同步。历史实验数据仍绑定各自 `git_commit` 与镜像 digest；演练 App 不配 `health`、canary 未启用，这两条路径在采集期间都没走过，结论不受影响，若要描述修复后行为需重新采样。判定线 `8d15283`、两批 CSV、meta、D1–D7 结论、§8.4 边界与 `docs/benchmark/` 一字未动，未开新实验 |
| 2026-12-29 | 外部评审三条呈现面问题收口：默认镜像 tag、release 旧结论、values 参数表 | ①`Chart.appVersion` 写 `0.1.0`、`values.yaml` 的 `image.tag` 留空，`_helpers.tpl` 用 `default .Chart.AppVersion` 兜底，默认渲染出不存在的 `ghcr.io/weirong-ui/kubestasis:0.1.0`；核 GHCR tag 列表只有 50 个 commit sha、49 个 `.sig` 与 `latest`，CI image job 只推 `${{ github.sha }}` 与 `latest`，cosign 签 digest。两处统一改为当前 HEAD 的 sha `0ed8c470b2013a7e2fbb77d7ac54b392ac709f0d`（manifest 核过 200），`_helpers.tpl` 保留兜底并注明别把 appVersion 改回版本号，chart README 安装节与主 README「用 Helm 装」同步说明 GHCR 没有语义化版本 tag。②`charts/kubestasis/README.md` 新增「values 参数表」，42 项逐项对应 `values.yaml`（脚本比对：表里的键都在、叶键全覆盖），主 README 的指向改到具体章节。③`hack/doc_consistency.py` 加第 9 类：两处默认值必须是同一个 40 位 sha 且相等、参数表的键必须真的存在于 `values.yaml`；反向验证注入旧 `0.1.0` / 空 tag、假参数 `image.notExist`、删章节标题，门分别报红，恢复后转绿。④v0.1.0 release 正文顶部加 2026-12-29 修订说明，点明「双副本选主与切换没实测」「副本-分钟 −12.5%（约 6σ）」「六种信号 QPS/RPS/CPU/QueueDepth/TTFT/KVCache」三处已被后续工作推翻或更新，分别指向 `ha-verification.md`、12-12 演练、`d2a-results.md` 与当前六种信号；「镜像只有 latest 和 commit sha 两种 tag」仍成立故原样保留，全文其余不改，`updated_at` 变为 2026-12-29T10:50:25Z。⑤issue #2 留 1 条说明评论后以 `completed` 关闭（12-09 开出后 20 天 0 评论），issue #1 仍 open；issue #2 原「不要做」里不改默认值、不碰 `doc_consistency.py` 是给外部贡献者划的范围，默认值本身的问题按评审第 1 条单独修，不在该任务内。Go 代码、徽章 163、CI 配置、判定线 `8d15283`、两批 CSV、meta、D1–D7 结论、§8.4 边界与 `docs/benchmark/` 一字未动，未开新实验 |
| 2026-12-29 | 晚间外部评审三条交付面收口：默认 sha 的 manifest 校验、文档链接门、Helm 示例去占位符 | ①评审第 3 条：第 9 类只判字面（40 位 sha + 两处相等），判不了这个 sha 是否真推到了 GHCR；两处一起改成还没 push 的 sha 时六道门照样绿、`helm install` 会 ImagePullBackOff。在 `.github/workflows/ci.yml` 的 image job 最后加一步：读 `Chart.appVersion` 与 `values.image.tag` 得到有效 tag，用 `docker buildx imagetools inspect` 核 GHCR manifest 存在（该 job 只在 main push 跑且已登录 GHCR）；核 tag 存在而不是核等于 `${{ github.sha }}`，因为 chart 默认值故意绑代码 HEAD `0ed8c470`，纯文档提交不产生新镜像内容。第 9 类注释同步为"由 image job 推完后的 manifest 校验兜底"。②评审第 4 条：README:42 的「docs（链接有效性）」名不副实，docs job 只查必需文档、README 图片引用、一致性门与脚本自测；`doc_consistency.py` 第 3 类只管报告 §3 表格里的归档链接。新增第 10 类：39 个 md 的相对链接目标必须存在、`#锚点` 按 GitHub heading slug 规则在目标文件里找得到标题，外部 URL / mailto / 代码块内示例豁免；现状 168 条相对链接 0 坏，反向验证注入坏相对链接、坏锚点分别报红，外部 URL 与围栏内伪链接放行，恢复后转绿。README 六道门标签改成准确清单。③评审第 5 条：主 README Helm 示例删掉 `--set image.tag=REPLACE_WITH_RELEASED_TAG`，说明段改为不带该参数时走 chart 默认、要换版本才显式指定，与 chart README 安装节一致。ci.yml 内联 Python 从文件提取后执行得到 `0ed8c470b2013a7e2fbb77d7ac54b392ac709f0d`；一致性门（现实断言 12 条、39 份文档链接/锚点）通过。image job 新增那一步本地跑不了，只由推送后 CI 的 image 门验证。Go 代码、徽章 163、判定线 `8d15283`、两批 CSV、meta、D1–D7 结论、§8.4 边界与 `docs/benchmark/` 一字未动，未开新实验 |

### 11.03 晚新踩的坑（已修，写进记忆）

1. **CRD schema 默认值先于 Mutating Webhook 落地**：`spec.replicas` 挂 `default=1` 时，webhook 的"跟随 minReplicas"永远被抢先填 1——跨字段默认的字段不能挂 schema 默认值（真集群实测确认，不是读文档猜的）
2. **自愈冷却期不能短于故障探测周期**：CrashLoop 的"删 Pod → 再进 CrashLoopBackOff"周期约 1-2 分钟；冷却 90s 时"冷却期内复发才升级"永不触发，L1 把 crash 副本从 1 扩到 3 空转。默认 3 分钟刚好覆盖
3. **caBundle 在 `clientConfig` 下**：patch 路径 `/webhooks/N/clientConfig/caBundle`，不是 `/webhooks/N/caBundle`
4. **rollout 完成 ≠ webhook 可服务**：endpoint 就绪有秒级延迟，CI 负向用例要对 InternalError 重试、只对 Forbidden 断言
5. **乒乓回滚**（本轮 kind CI 抓到的真 bug）：回滚到 v1 成功后，旧 RS 的 crash Pod 还没清完，下一轮 Inspect 仍不健康 → "上一个不同镜像"恰好是刚滚走的 v2-crash → 滚回坏版本（v2→v1→v2，同一秒内两次 L3；DD 本地没暴露是因为缓存/滚动时序碰巧错开）。修复：`Inspect` 报告携带 `BadImages`（不健康 Pod 的镜像），L3 选版排除坏镜像；CI 增加"回滚后再盯 3 分钟"的防乒乓断言。教训：**回滚类逻辑的验证不能停在"看到回滚发生"，必须验证"停在回滚结果上"**

### 11.04 压测轮踩的坑

1. **Prometheus 的 `scrape_timeout` 必须 ≤ `scrape_interval`**：为了扛住饱和 Pod 的慢 `/metrics` 把 timeout 调到 20s，却忘了 interval 还是 5s —— Prometheus 直接拒绝启动、整轮压测的 QPS 信号全为 0（run3 报废）。且它崩得不明显：Pod 在 CrashLoopBackOff，压测脚本照常出数据，只是那一列恒为 0
2. **写 spec 会立刻触发下一轮 Reconcile**：冷却起点放在 status 里，就得考虑下一轮读到的是不是本轮写的值。run4 观察到渐进缩容 3→2→1 在一个采样窗口连跳（该轮报废），当时的解释是 spec patch 引发的 Reconcile 读到旧 status、冷却形同虚设，但这个归因未证实：D2a 11 轮与遥测 pilot 3 轮都没复现，也没有关掉 pre-write 的对照实验。现在的处理是**先写 status 再写 spec，顺序防御性保留**，不声称「先写必先到 cache」，也不把顺序当成已验证的正确性依据。见 [d2a-results.md](benchmark/d2a-results.md) 与 [telemetry-pilot-results.md](benchmark/telemetry-pilot-results.md)
3. **压测对照的前提是"两边都真的在跑"**：run3 里 HPA 侧数据完全正常、KS 侧恒为 1 副本——看起来像"KS 不扩容"，实际是监控栈挂了。看对照数据的第一件事是验证**对弱势一侧的输入是否存在**，而不是急着解释结果

### 11.04 晚 Helm 验证踩的坑

1. **kustomize 与 Helm 双装 = 两套 MutatingWebhook 同时生效**：Helm 装到新命名空间后把旧 kustomize manager 缩到 0，但旧 webhook 配置（failurePolicy=Fail）还挂在集群里、service 已无后端 → **所有 App 写入（包括摘 finalizer 的 Update）全部被拒**，App 卡 Terminating、reconcile 只报 connection refused。表象是"新控制器挂了"，实际是死掉的那套在拦人。迁移必须先 `make undeploy` 拆干净旧 webhook 配置，再 `helm install`；已写进 charts/kubestasis/README.md 的"迁移注意"
2. **CRD 在 Helm `crds/` 目录只在首次 install 创建，升级不更新 schema**：本地验证时新版字段（readiness 等）被 apiserver 静默剪掉（pruning），且 kubectl apply 不报错——`last-applied-configuration` 注解里还留着字段，极具迷惑性。升级 chart 后必须手动 `kubectl apply -f charts/kubestasis/crds/`，NOTES.txt 里已提示
