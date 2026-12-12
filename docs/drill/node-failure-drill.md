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

判定线以 `8d15283`（2026-12-12T18:23:04+08:00）提交，早于两批采集。该提交只改文档与 CI 必需文件列表，控制器二进制仍与 §二 登记的 `b319dbc` 一致：两个 manager Pod 的 `imageID` 都是 `sha256:f69caed54cd96ed873c109e0d69f8a8c5c712c4fa6c97ab88af0b750c6995e12`，与 GHCR 上该 tag 的 amd64 config digest 相同，`image` 字段就是登记的完整 tag。

采集分两批，脚本与产物都在 [docs/drill/artifacts/](artifacts/)：

| 批次 | 窗口（UTC） | 采样 | 内容 |
|---|---|---|---|
| 主窗口 | 10:29:14 – 10:41:13（720s） | 621 个 1s 点、272 个 5s 决策区间、1848 行节点状态 | 基线 + S1 节点宕 + S2 SIGSTOP + S3 网络分区 |
| S3b | 10:45:23 – 10:49:22（240s） | 206 个 1s 点、94 个 5s 决策区间、615 行节点状态 | 把 D5 的分区规则下到 Pod 流量实际经过的链之后补跑 |

两批采样最大间隔分别是 1.31s 和 1.305s，没有超过 10 秒的中断。集群里没有别的 KubeStasis manager；App 全程 `Stable`，没进 `Healing` 或 `RollingBack`；所有注入都在观察窗内恢复，最终三节点 Ready、App 2/2。§五 五条判废规则零触发。

### 8.1 逐项结论

| 编号 | 实测 | 结论 |
|---|---|---|
| D1 反亲和真实分散 | 两个 manager Pod 分别落在 `vm-0-13-ubuntu` 与 `vm-0-2-ubuntu`，主窗口 `nodes.csv` 各 616 行、S3b 各 205 行；control-plane 上始终没有 manager（对应 616 / 205 行空值） | 满足 |
| D2 节点级接管 | S1 在 10:30:20 停掉 leader 所在 worker 的 kubelet 与 containerd，节点 10:31:10 `Unknown`、10:32:11 `True`；45s 内 lease 未易主，**按判定线记为异常** | 异常，但成因是注入边界，见 8.2 |
| D3 不重复执行 | 主窗口 272 个区间、S3b 94 个区间，两个 Pod 决策计数同时增长均为 0 次；`spec.replicas` 全程恒为 2，峰值 2；ScaleUp 决策峰值合计主窗口 4 次（`z9bf7` 3 + `c29km` 1）、S3b 2 次 | 满足 |
| D4 SIGSTOP 冻结 leader | 10:33:29 注入，10:33:49 lease 从 `z9bf7` 切到 `c29km`，20s（判定线 45s）；`pods.txt` 里 `10:33:49.318614 successfully acquired lease` 与 `became leader` 事件同秒；SIGCONT 后 holder 保持 `c29km`，旧 leader 没抢回 | 满足 |
| D5 网络分区 | S3 在 10:36:37 只在宿主机 `OUTPUT` 链加 DROP，节点 10:37:30 `Unknown`、10:38:27 `True`，但 lease 未易主，**按判定线记为异常** | 异常，成因见 8.2；S3b 补齐 |
| D6 恢复后收敛 | S1 与 S3 恢复后 `currentReplicas` 都从 1 回到 2；主窗口收尾和 S3b 收尾（10:49:34）均为 2/2 `Stable` | 满足 |
| D7 standby 决策计数 | `c29km` 在 10:33:56 之前恒为 0，`z9bf7` 在 10:33:36 之后恒为 0，按 Pod 取数才能看到真实决策量 | 只记录不判定 |

`lease.txt` 收尾时 `leaseDurationSeconds: 15`、`leaseTransitions: 2`、`renewTime: 10:41:18`，与 20 秒接管和 15 秒租约期的默认参数对得上。

### 8.2 两次「未易主」不是控制器没接管

D2 和 D5 都按判定线记了异常，但证据表明这两次 leader 一直在正常续约，接管路径根本没有被触发：

- **S1**：`z9bf7` 的决策计数在 10:31:12 到 10:32:08 期间从 51 涨到 58，节点 `Unknown` 的整整 61 秒里没有停过。`systemctl stop containerd` 没有终止已运行的容器进程，Pod 网络也不依赖 kubelet，所以 leader 仍能连 apiserver、仍能 reconcile。lease 收尾 `renewTime` 是 10:41:18，说明它此后也一直在续约。节点心跳丢了，控制面连接没丢。
- **S3**：`c29km` 的决策计数在 10:36:40 到 10:38:13 期间从 14 涨到 31。宿主机 `OUTPUT` 链只管宿主机自己发出的包，Pod 发出的包经 veth 进来后走 `PREROUTING` / `FORWARD`，因此规则只切断了 kubelet 心跳（节点 `Unknown`），leader 到 apiserver 的续约照常。

这两格的异常来自注入手段的边界，不是控制器缺陷，也不是判定线写错。判定线没有改，异常照记，成因单列在这里。真正触发过接管的是 S2 和补充的 S3b。

还有一个口径上的旁证：`events.txt` 里只有 3 条 `KubeStasisScaleUp`（10:30:21、10:33:31、10:36:40），而决策计数器给出的 ScaleUp 是 4 次。EventRecorder 把相同 message 的事件聚合了，`ha-verification.md` §五 那个坑在三节点上照样成立，判定次数继续用计数器。

### 8.3 S3b：把分区做完整

S3b 在 10:45:40 同时往 `OUTPUT` 和 `FORWARD` 链插 DROP 到 `172.19.0.7:6443` 的规则，10:47:48 删除。注入时刻与判定口径仍用 D5，不改判定线；这一轮是 S3 暴露规则下错链之后补跑的，产物单独放在 [artifacts/s3b/](artifacts/s3b/)。

- 10:46:01 lease 从 `c29km` 切到 `z9bf7`，**接管 21s**（判定线 45s）。`pods.txt` 里 `10:46:01.339320 successfully acquired lease` 与 `became leader` 事件同秒。
- 被隔离的 leader 日志给出直接证据：`10:46:27`、`10:47:00`、`10:47:34` 三条 `error retrieving resource lock ... Get "https://10.96.0.1:443/...": dial tcp 10.96.0.1:443: i/o timeout`。它确实连不上 apiserver，续约停了。
- 节点 `vm-0-2-ubuntu` 10:46:35 `Unknown`，恢复规则后 10:47:56 `True`；10:49:34 收尾是 2/2 `Stable`，lease 仍指 `z9bf7`，旧 leader 恢复后没有抢回去。
- 94 个决策区间里两个 Pod 同时增长 0 次，`spec.replicas` 恒为 2。完整分区下没有出现双 leader。

`c29km` 的计数在 10:45:59 变成 0 且此后不再出现，对应 apiserver 的 pods/proxy 已无法到达被隔离的 leader Pod；`z9bf7` 从 10:46:04 开始计数增长，接上了接管后的决策。

### 8.4 边界

这批结果只描述上面两批采集窗口里、这套镜像与集群版本下的轨迹。不做检验、不补 p 值、不宣称显著或因果，也不拿它去改 D2a 与稳定窗口扫描的判定线或结论；`docs/benchmark/` 下一字未动。

演练补上的是 `ha-verification.md` §六 里的三格：多节点反亲和真实分散（D1）、进程冻结与网络分区下的选主语义（D4、S3b）、节点级故障下的工作负载行为（D2、D6）。没有补上的：控制面组件自身容灾、冷却与稳定窗口、自愈分级、Webhook 双副本准入、以及压测结论的混部与真实流量回放边界，理由见 §七。

S1 和 S3 保留在产物里，跟 `ha-verification.md` 保留判定式冲突那一轮的做法一样：把注入手段的边界留下来，比只留跑顺的那一轮有用。

### 8.5 复算

`artifacts/analyze.py` 只读复算两批 CSV，输出时间窗、注入时刻、lease 变化点、节点状态区间、按 Pod 的决策计数峰值、D3 同时增长区间和计数变化点：

```bash
python docs/drill/artifacts/analyze.py docs/drill/artifacts
python docs/drill/artifacts/analyze.py docs/drill/artifacts/s3b
```

同目录下的 `deploy.sh`、`collect.sh`、`drill_run.py`、`s3b_run.py` 是这轮部署、采集与注入编排的脚本，`injections.txt` 记了每次注入与恢复的 UTC 时刻。

交付时做了脱敏，脚本不再是采集时运行的原始版本：`drill_run.py` 里的三个公网 IP 改为按环境注入（`DRILL_CP` 是 control-plane 公网 IP，`DRILL_NODES` 是 hostname → 公网 IP 的 JSON 字典，`DRILL_SSH_KEY` 可覆盖密钥路径），日志不再输出 `ip=`；两批 `injections.txt` 的 `ip=` 值替换为 `[redacted]`，节点名与时刻不变。另给 `collect.sh` 的 `pods` 列加了 `|| pods="?"` 兜底，kubectl 失败时记 `?` 而不是 0。

脱敏只替换 IP 字面量并去掉日志里的 IP 输出，注入逻辑、时刻、判定口径和所有 CSV 数值未改；复算与判定口径都不修改任何产物。要重跑注入，按上面三个环境变量填自己的机器拓扑即可，节点名与内网地址的登记见 §二。
