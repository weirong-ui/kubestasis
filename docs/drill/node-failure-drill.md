# 三节点故障演练：判定线与结果

`docs/ha-verification.md` §六 列了四条单节点集群覆盖不到的残余：网络分区导致的脑裂、节点级容灾、多节点下反亲和的实际分散、Webhook 双副本的准入表现。这份演练在 kubeadm 三节点集群上补前三条，顺带记录 §六 末段那个 standby 决策计数全 0 的副作用。第四条（Webhook 双副本准入）这轮仍不覆盖，webhook 保持关闭。

判定线先于数据：本文件先以**不含结果节**的版本提交，随后才部署工作负载、注入故障；结果在采集结束后补写。git 提交顺序可以核这个先后。

## 一、边界

- 不参与 D2a 与稳定窗口扫描的判定，不改它们的判定线，不动 `docs/benchmark/` 下任何产物、meta 或结论。
- 不做统计检验，不补 p 值，不宣称显著、因果或「当前 main 的完整行为认证」。产物是一段能回放的轨迹。
- 集群是腾讯云按量 CVM 上的 kubeadm，演练只观察应用层 Operator（manager 双副本、被测 App）。**etcd / apiserver 等控制面组件自身的容灾属于集群运维素材，不写进项目结论**。
- 不修改控制器、CRD、chart templates、`hack/doc_consistency.py` 与任何实验脚本；演练用的采集脚本只读取集群状态。

## 二、环境（采集前登记）

| 项 | 值 |
|---|---|
| 集群 | 腾讯云 CVM 自建 kubeadm，1 control-plane + 2 worker |
| Kubernetes | v1.36.8（kubeadm v1.36.8 / containerd 2.2.1 / flannel） |
| 节点 | `vm-0-7-ubuntu` 172.19.0.7 control-plane（NoSchedule）；`vm-0-13-ubuntu` 172.19.0.13、`vm-0-2-ubuntu` 172.19.0.2 worker |
| controller 镜像 | `ghcr.io/weirong-ui/kubestasis:b319dbce48544c61231b93316595af301910f670`，对应 HEAD `b319dbc` |
| 本地 HA 那轮 | `docs/ha-verification.md` §七，Kubernetes v1.36.1、单节点、镜像 `kubestasis:ha1`、源码 `c076560` |

集群版本与本地那轮的 v1.36.1 不同，是源里 v1.36 的最新补丁；镜像 tag 与提交绑定，不额外构建控制器镜像。

## 三、被测形态

沿用 `ha-verification.md` §二，不另造配置：Helm chart `replicaCount=2`、`leaderElection=true`、webhook 关闭；假 Prometheus 固定返回 QPS=105；App 单信号 QPS 目标 100，期望副本恒为 `ceil(105/100)=2`。把 `spec.replicas` 人为复位到 1，控制器就再走一次 `1 -> 2` 的决策，每轮都能看「这次扩容是不是只发生了一次」。

kubeadm 默认给 control-plane 打 NoSchedule taint，两个 manager Pod 应落在两个 worker 上，故障注入因此可以打在**有 manager 的节点**上。

App 沿用 `hack/ha-verify.sh` 的配置：`cooldownSeconds: 0`、`scaleDownStabilizationSeconds: 0`、不配 `health`。所以这轮**不观察**冷却窗口、稳定窗口与自愈分级动作；按 12-08 修好的契约，省略 `health` 时自愈不应介入，若 App 仍进入 `Healing`，按判废规则处理。

## 四、判定线（采集前定稿）

以下是「必须记录的轨迹」和「明确记异常的条件」，不是显著性检验。每项只有「按口径记录」与「记录为异常」两种结果。判定口径沿用 `ha-verification.md` §三 / §四 那套已经跑通过的，不另立标准。

| 编号 | 观察项 | 判定口径 | 异常条件 |
|---|---|---|---|
| D1 | 反亲和真实分散（补 §六-3） | 两个 manager Pod 的 `spec.nodeName` | 落在同一节点 |
| D2 | 节点级接管（补 §六-2） | 在 leader 所在 worker 停 kubelet 造成 NotReady，记录 lease `holderIdentity` 切到另一节点 standby 的时延，沿用 H2 的 45s | 45s 内未易主 |
| D3 | 不重复执行（沿用 H3） | 每 5s 抓每个 manager 的 `kubestasis_scaling_decisions_total`（走 apiserver pods/proxy），按 Pod 取峰值；同一采样区间至多一个 Pod 计数增长 | 任一区间两个 Pod 同时增长 |
| D4 | SIGSTOP 冻结 leader（补 §六-1） | 冻结 leader 所在节点的 controller 进程，记录 lease 是否易主、决策计数是否出现两个 Pod 同时增长；恢复用 SIGCONT | 只描述，异常条件同 D3 |
| D5 | 网络分区（补 §六-1） | 用 iptables 切断 leader 所在 worker 到 apiserver:6443，观察同 D4；恢复删规则 | 只描述，异常条件同 D3 |
| D6 | 恢复后收敛（沿用 H4 / wait_two） | 故障恢复后 `spec.replicas` 与 `status.currentReplicas` 回到 2 | 90s 内未回到 2 |
| D7 | standby 决策计数副作用（§六 末段） | 双副本都监听 `:8080/metrics`，Service 轮询到 standby 会读到全 0；按 Pod 区分采样 | 只记录不判定 |

判定次数一律用决策计数器，不用 `kubectl get events` 数条数：EventRecorder 会把相同 message 的事件聚合成一条，用它数「扩容几次」会稳定得到 1（`ha-verification.md` §五）。

## 五、判废规则

沿用 `ha-verification.md` §四，加一条节点特有的：

- 集群里还有别的 KubeStasis manager 在跑（抢同一个 App，事件和决策计数归不到被测的两个副本头上）。
- 镜像 digest 与 §二 登记的 tag 不符。
- 采样中断超过 10 秒（包括 kubectl 超时、apiserver 重启）。
- App 在这轮进入 `Healing` 或 `RollingBack`。
- 注入动作没能在限定时间内恢复，或恢复后集群没回到三节点 Ready，后续场景全部作废。

## 六、采集方式

复用 `hack/ha-verify.sh` 的采样框架（1s `samples.csv`、5s `metrics.csv`、events、manager 日志、lease），在 control-plane 上跑一个演练采集脚本；故障注入只在 worker 节点内部执行，注入与恢复时刻单独记 `injections.txt`。产物落在 `docs/drill/artifacts/`：

| 文件 | 内容 |
|---|---|
| `samples.csv` | 每秒：时间戳、lease holder、holder 是否存在、App `spec.replicas`、`status.currentReplicas`、Pod 数 |
| `metrics.csv` | 每 5 秒：每个 manager 的 `kubestasis_scaling_decisions_total` 与其中 `action="ScaleUp"` 的部分 |
| `nodes.csv` | 节点状态变化时：三节点 Ready/NotReady、两个 manager Pod 的 `nodeName` |
| `events.txt` | 窗口内 App 的事件，只作旁证，不参与判定 |
| `pods.txt` / `lease.txt` | manager 日志与 Lease 对象 |
| `injections.txt` | 每次注入与恢复的动作、目标节点、时刻 |
| `summary.md` | 七个观察项的逐项结论与关键数值 |

注入后逐项恢复：停掉的 kubelet 启回来、SIGSTOP 的进程 SIGCONT、iptables 规则删掉。脚本只读集群状态，破坏性操作仅限被测命名空间里的 leader Pod、`spec.replicas` 复位，以及 worker 上的故障注入。

## 七、不覆盖什么

- etcd / apiserver / controller-manager 等控制面组件自身的容灾（见 §一）。
- 冷却窗口、稳定窗口、自愈分级动作（App 配置里这几项全为 0 或不启用，见 §三）。
- Webhook 双副本的准入表现（`webhook.enabled=false`）。
- 压测结论的剩余边界：混部、真实流量回放、多节点下的副本-分钟对比。演练不重算 D2a 指标，也不填这几格。

## 八、结果

采集前留空，采集结束后补写。
