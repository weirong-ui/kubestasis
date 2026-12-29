# KubeStasis Helm Chart

kustomize 之外的第二种安装形态。两者装的是同一个控制器，只是打包方式不同：

| | kustomize（`config/`） | Helm（`charts/kubestasis`） |
|---|---|---|
| 适用 | 开发、CI e2e、读源码 | 交付给别人的集群 |
| 参数化 | 改 manifest / overlay patch | `values.yaml` |
| Webhook 证书 | `hack/webhook-certs.sh` 自签脚本 | chart 内自签（升级自动重签+滚动）或 cert-manager |
| CRD | `kubectl apply -k config/crd` | `crds/`（仅首次安装创建） |

## 安装

默认镜像 tag 是 `Chart.appVersion`，与 `values.yaml` 的 `image.tag` 一致，都指向 GHCR 上真实存在的 commit sha。CI 的 image job 只推 commit sha 与 `latest`，没有 `0.1.0` 这类语义化版本 tag，所以别把 `appVersion` 改回版本号，也别设 `--set image.tag=latest`（准入策略本来就拒 `:latest`）。换版本时两处一起改，`hack/doc_consistency.py` 会比对。

```bash
# 最小安装（伸缩引擎休眠，其余能力可用）
helm install kubestasis ./charts/kubestasis -n kubestasis-system --create-namespace

# 打开伸缩：指向集群内 Prometheus
helm install kubestasis ./charts/kubestasis -n kubestasis-system --create-namespace \
  --set prometheus.url=http://prometheus.monitoring.svc.cluster.local:9090 \
  --set prometheus.window=1m

# 带 Admission Webhook（自签证书，不依赖 cert-manager）
helm install kubestasis ./charts/kubestasis -n kubestasis-system --create-namespace \
  --set webhook.enabled=true

# 本地镜像/kind 演示
helm install kubestasis ./charts/kubestasis -n kubestasis-system --create-namespace \
  --set image.repository=kubestasis --set image.tag=p8
```

## values 参数表

下表逐项对应 [values.yaml](values.yaml)，默认值就是不带 `--set` 时生效的值。注释里写过的坑一并带过，免得开参数时还要回头翻文件。

### 镜像

| 参数 | 默认值 | 说明 |
|---|---|---|
| `image.repository` | `ghcr.io/weirong-ui/kubestasis` | 控制器镜像仓库 |
| `image.tag` | `0ed8c470b2013a7e2fbb77d7ac54b392ac709f0d` | 与 `Chart.appVersion` 一致的 commit sha；GHCR 只推 sha 与 `latest`，没有语义化版本 tag |
| `image.pullPolicy` | `IfNotPresent` | 本地 kind 演示可设成 `Never` 配 `--set image.repository=kubestasis --set image.tag=p8` |
| `imagePullSecrets` | `[]` | 私有仓库凭据 |

### 命名与命名空间

| 参数 | 默认值 | 说明 |
|---|---|---|
| `nameOverride` | `""` | 覆盖 chart 名 |
| `fullnameOverride` | `""` | 覆盖生成的资源名前缀 |
| `namespaceOverride` | `""` | 默认装进 release 的命名空间；想固定到 `kubestasis-system` 就设它 |

### 副本与高可用

| 参数 | 默认值 | 说明 |
|---|---|---|
| `replicaCount` | `1` | manager 副本数 |
| `leaderElection` | `true` | `replicaCount > 1` 时必须为 `true`，否则多个 manager 争抢同一个 App |
| `podDisruptionBudget.enabled` | `true` | 仅 `replicaCount > 1` 时生效；不想要就显式设 `false` |
| `podDisruptionBudget.minAvailable` | `1` | drain 时至少留一个 manager |
| `serviceAccount.create` | `true` | 是否创建 ServiceAccount |
| `serviceAccount.name` | `""` | 留空则用 fullname |
| `serviceAccount.annotations` | `{}` | ServiceAccount 注解 |
| `rbac.create` | `true` | 是否创建 ClusterRole 与绑定 |

### 伸缩与自愈

| 参数 | 默认值 | 说明 |
|---|---|---|
| `prometheus.url` | `""` | 留空则伸缩引擎休眠，部署、自愈、webhook 不受影响；指标标签约定 `{app="<App 名>", namespace="<App 命名空间>"}` |
| `prometheus.window` | `5m` | 指标查询窗口 |
| `healCooldown` | `3m` | 自愈动作之间的观察期。不要低于 `2m`：CrashLoop 的"删 Pod → 再次 CrashLoop"探测周期约 1–2 分钟，短于它会导致"冷却期内复发才升级"永不触发 |

### 资源与调度

| 参数 | 默认值 | 说明 |
|---|---|---|
| `resources.requests.cpu` | `50m` | 容器 CPU request |
| `resources.requests.memory` | `64Mi` | 容器内存 request |
| `resources.limits.cpu` | `500m` | 容器 CPU limit |
| `resources.limits.memory` | `256Mi` | 容器内存 limit |
| `podAnnotations` | `{}` | Pod 注解 |
| `nodeSelector` | `{}` | 节点选择 |
| `tolerations` | `[]` | 容忍 |
| `affinity` | `{}` | 自己设了就完全按自己的来，chart 不再注入软反亲和 |

### 指标

| 参数 | 默认值 | 说明 |
|---|---|---|
| `metrics.service.enabled` | `true` | 是否创建 metrics Service |
| `metrics.service.port` | `8080` | `/metrics` 端口 |
| `metrics.service.annotations` | `{}` | Service 注解 |
| `metrics.serviceMonitor.enabled` | `false` | 需要集群里已有 Prometheus Operator 的 ServiceMonitor CRD |
| `metrics.serviceMonitor.interval` | `30s` | 抓取间隔 |
| `metrics.serviceMonitor.scrapeTimeout` | `10s` | 抓取超时 |
| `metrics.serviceMonitor.additionalLabels` | `{}` | 追加给 ServiceMonitor 的标签 |

### 准入 Webhook

| 参数 | 默认值 | 说明 |
|---|---|---|
| `webhook.enabled` | `false` | 打开后创建 webhook Service 与 Mutating/ValidatingWebhookConfiguration |
| `webhook.failurePolicy` | `Fail` | 控制器不可用时 App 的创建/更新会被拒绝；想更宽容可设 `Ignore`，代价是非法 App 能写进去 |
| `webhook.timeoutSeconds` | `10` | 准入超时 |
| `webhook.certManager.enabled` | `false` | `true` 需要集群已装 cert-manager，且 `issuerRef` 指向存在的 issuer |
| `webhook.certManager.issuerRef.name` | `selfsigned-issuer` | issuer 名 |
| `webhook.certManager.issuerRef.kind` | `ClusterIssuer` | issuer 类型 |
| `webhook.certManager.issuerRef.group` | `cert-manager.io` | issuer API group |
| `webhook.selfSignedCertDays` | `3650` | cert-manager 关闭时自签证书的有效期（天）；升级会重签并触发滚动重启 |
| `webhook.namespaceSelector.matchExpressions` | `NotIn` `[kube-system, kube-public, kube-node-lease]` | 跳过这些命名空间的 App 准入校验 |

## 验证

```bash
kubectl -n kubestasis-system rollout status deploy/kubestasis-kubestasis
kubectl apply -f config/samples/app_v1alpha1_app.yaml
kubectl -n default get app -w

# 决策指标（"为什么这次没扩"）
kubectl -n kubestasis-system port-forward svc/kubestasis-kubestasis-metrics 8080:8080
curl -s localhost:8080/metrics | grep kubestasis_scaling
```

接 Prometheus Operator 时开 `--set metrics.serviceMonitor.enabled=true`。生成的
ServiceMonitor 带 `honorLabels: true`：决策指标的 `namespace` 是**被伸缩 App 的命名空间**
（业务语义），不开它会被目标标签（控制器 Pod 所在 ns）覆盖、原值改名 `exported_namespace`，
按 App 过滤的面板和录制规则就全空了。现成面板见 [deploy/monitoring/grafana](../../deploy/monitoring/README.md)。

## 高可用（双副本选主）

```bash
helm install kubestasis ./charts/kubestasis -n kubestasis-system --create-namespace \
  --set replicaCount=2
```

`replicaCount > 1` 时 chart 自动补两件东西，都不需要额外开关：

- **PodDisruptionBudget** `minAvailable: 1`：节点 drain 时逐出 Pod，没有 PDB 可能两个副本同时被赶走，控制面停摆到新 Pod 调度起来。不想要就 `--set podDisruptionBudget.enabled=false`。
- **Pod 软反亲和**（`kubernetes.io/hostname`）：两个 manager 优先不同节点。用 `preferred` 不是 `required`，单节点集群（kind、Docker Desktop）照样能调度，只是退化成同节点。自己设了 `affinity` 就完全按自己的来。

选主由 `--leader-elect` 驱动，Lease 名 `kubestasis.io`，在 manager 所在命名空间。同一时刻只有一个 manager 跑控制器，另一个空转等接管。**验证记录见 [docs/ha-verification.md](../../docs/ha-verification.md)**：两个副本时的 Lease 唯一性、杀 leader 的接管时延、切换期间扩容是否重复执行。

两点必须知道的副作用：

- **指标会在副本之间跳。** 两个副本都监听 `:8080/metrics`，但只有 leader 的计数器在动。Service 轮询到 standby 时会读到全 0 的 `kubestasis_scaling_decisions_total`。多副本下按 `pod` 区分或只对 leader 采样，否则面板会出现锯齿。
- **Webhook 两个副本都能收。** 证书走同一个 Secret，不会错配；`failurePolicy: Fail` 时任一副本不可用都可能放大准入延迟，双副本提高了可用性也提高了这一层的复杂度。

## 升级与 CRD

`crds/` 下的 CRD **只在首次安装时创建**，`helm upgrade` 不会更新 schema
（Helm 的既定行为，不是本 chart 的疏忽）。升级后手动执行：

```bash
kubectl apply -f charts/kubestasis/crds/
```

不这么做的话，新版本新增的字段（比如 `scaleDownStabilizationSeconds`）会被
apiserver 当作未知字段剪掉，表现为"配置了但没生效"。

## Webhook 证书的两条路

- `webhook.certManager.enabled=true`：需要集群已装 cert-manager，且
  `webhook.certManager.issuerRef` 指向一个存在的 issuer。证书自动续期。
- 默认（false）：chart 用 Helm 的 `genSelfSignedCert` 现场生成自签证书。
  **每次 `helm upgrade` 都会重签**，Deployment 上的 `checksum/webhook-cert`
  注解会触发滚动重启，避免"旧 Pod 拿旧证书、caBundle 已更新"的错配
  （错配的表现是所有 App 创建/更新在准入阶段失败，`failurePolicy=Fail` 时尤其致命）。

## 注意事项

- **从 kustomize 迁移到 Helm 时，先把旧的拆干净**（`make undeploy` 或删掉旧命名空间与旧
  `Mutating/ValidatingWebhookConfiguration`），再 `helm install`。两套共存时 webhook 会同时生效：
  旧那套的 service 已无后端（manager 缩到 0 或删掉），`failurePolicy=Fail` 之下**所有** App
  写入——包括控制器摘 finalizer 的 Update——都会被 connection refused 打回，App 卡在
  Terminating。表象是"新装的控制器有毛病"，实际是死掉的那套在拦人（真集群踩过）。
- `failurePolicy: Fail`：控制器不可用时 App 的创建/更新会被拒绝。演示前先确认
  manager Pod Ready；生产环境想更宽容可设 `webhook.failurePolicy: Ignore`，
  代价是控制器挂掉时非法 App 能写进去。
- `replicaCount > 1` 时必须保持 `leaderElection: true`，否则多个 manager 会争抢同一个 App。
- 指标标签约定 `{app, namespace}` 由控制器注入的 `APP_NAME`/`POD_NAMESPACE` 保证，
  PromQL 里直接用这两个标签即可。
