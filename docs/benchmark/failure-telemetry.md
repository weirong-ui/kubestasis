# 失败请求遥测契约（D2a 后置，2026-12-04）

> 状态：**采集能力已就绪，尚无真实数据**。本文只定义契约与边界，不含结论。
> 判定线仍以 [d2a-protocol.md](d2a-protocol.md) §4 为准；本文不新增任何检验。

## 1. 为什么要补

2026-12-03 外部评审指出，[d2a-results.md §5](d2a-results.md) 把失败请求摊开后，
KS 五轮分成 112/120/120 与 669/704 两档，而两档的副本变更次数几乎相同
（run-03、run-07 都是 7 次变更、3 次缩容）。变更次数解释不了分叉。

根因是**观测单位太粗**：D2a 的 `meta` 只有轮末一次性的 `loadgen stats: ok=.. fail=..`，
每轮一个数，既没有失败时刻，也没有错误类型。连接被 reset、超时、Pod 终止后
Service 还有旧 Endpoint，这几种失败混在同一个数里；Pod 终止时刻也对不上。
KS 五轮失败数 σ≈312、变异系数 ≈0.9，副本-分钟那边 σ 只有 0.3——方差全在这一个数上。

补采集的目的只有一个：把观测单位从「每轮一个总数」换成「每次失败一条事件，
按错误类型分组，按缩容事件对齐」。**这不是给 D2a 补判定线**，D2a 的统计部分
按协议 §5.4 已经封板；它是给下一份协议（稳定窗口扫描）降方差用的前置工具。

## 2. 数据契约

由 `hack/benchmark.sh --telemetry` 产生，与 D2a 的长表 CSV 并存：

| 文件 | 内容 | 生产者 |
|---|---|---|
| `run-NN.failures.jsonl` | 一行一个失败事件，JSON | 轮末从 loadgen Pod 的 stdout 全量筛 `LOADGEN_FAIL ` 前缀 |
| `run-NN.pod-events.json` | `kubectl -n bench get events -o json` 原样 | 轮末一次性抓取 |
| `run-NN.meta.txt` | 追加 `telemetry=1`、`demoapp_image=...`、`failures_file=`、`failures_events=N`、`pod_events_file=` | 轮末 |
| `run-NN.csv` | **不变**，`replicas` 下降的采样点充当缩容事件时刻的代理 | 采集循环 |

事件行字段（见 `cmd/demoapp/main.go` 的 `failEvent`）：

```json
{"ts":"2026-12-04T05:46:47.123456789Z","kind":"connection_refused","status":0}
```

- `ts`：RFC3339Nano **UTC**，与 `meta.started_at` 同一时间基准；
- `status`：HTTP 状态码，网络错误为 `0`；
- 故意不写 target URL 与错误全文。突发档 150 QPS 若全失败，一轮约 7.2 万条事件，
  每行 ~70B 合计约 5MB，低于 kubelet 默认 10Mi 日志轮转阈值；塞全文会翻几倍，
  反而可能把事件流头部裁掉。

八类互斥的 `kind`（`classifyFailure`，单测在 `cmd/demoapp/main_test.go`）：

| kind | 判定 | 典型来源 |
|---|---|---|
| `connection_refused` | err 含 `connection refused` | 缩容后 Pod 已终止、连接打到旧 Endpoint |
| `timeout` | `net.Error.Timeout()` 或 err 含 `deadline exceeded` / `timeout` | client 2s 超时 |
| `eof` | err 含 `EOF` | 连接被中途断开 |
| `dns` | err 含 `no such host` / `lookup ` | Service 解析抖动 |
| `network_other` | 其余网络错误 | reset by peer 等 |
| `http_5xx` | `status >= 500` | 服务端错误（含注入的 500） |
| `http_4xx` | `400 <= status < 500` | 客户端错误 |
| `http_other` | 其余状态码 | 3xx 等 |

`loadgen stats: ok=.. fail=..` 每 10s 那行**原样保留**，D2a 的轮末抓取与
`d2a_analyze.py --failures` 不依赖新文件，回归不变。

## 3. 时间基准与对齐

三路时间统一换算成相对 `meta.started_at` 的秒（`hack/d2a_failalign.py`）：

- 失败事件：`parse_ts(e.ts) - parse_ts(started_at)`，纳秒戳截到微秒；
- 缩容事件：CSV 里 `replicas` 由 a 降到 b 的第一个采样点，秒级精度；
- Pod 终止：`Killing`（kubelet 发 SIGTERM）与 `SuccessfulDelete`（replicaset
  controller 删 Pod）事件的 `lastTimestamp` / `eventTime`。

对齐输出：按 `kind` 计数、每个缩容点 ±30s 窗口内的失败数、与该点最近的
Pod 终止事件时差。`Killing` 与 `SuccessfulDelete` 可能描述同一个 Pod 的两次事件，
所以脚本只把它们当**时刻列表**，不当作独立失败计数；时差里会标明是哪一种。

时间基准精度是 ±1s：`started_at` 只到秒，且 `START=$SECONDS` 在写 meta 之后
几百毫秒才取。这个精度够判「失败是不是集中在缩容窗口里」，不够判毫秒级因果。

## 4. 启用方式

```bash
# 1. 构建带事件输出的负载镜像（离线路径，脚本会交叉编译静态二进制）
bash hack/benchmark/build-telemetry-image.sh

# 2. 跑一轮（不带 --telemetry 时行为与 D2a 的 11 轮完全一致）
bash hack/benchmark.sh --arm ks --run-id 01 --pair 1 \
  --telemetry --demoapp-image kubestasis-demoapp:v2-telemetry

# 3. 对齐（只描述，不做检验）
python hack/d2a_failalign.py --run docs/benchmark/d2a/run-01
python hack/d2a_failalign.py --dir docs/benchmark/d2a --window 30
python hack/d2a_failalign.py --selftest          # 合成数据自测，CI docs 门跑这条
```

换镜像不改仓库里的 `arm-*.yaml`：脚本把清单 `sed` 到临时目录再 apply，
D2a 的清单保持 `726580b` 时的原样。逐条事件默认开启，Pod 环境变量
`LOADGEN_FAIL_EVENTS=0` 可关。

构建走离线路径是 2026-12-04 实测改的：原先的多阶段 Dockerfile 要拉
`golang:1.22` 和 `gcr.io/distroless`，本机 gcr.io 无 HTTPS 代理直接超时，
`# syntax` 行去加速节点拉 BuildKit frontend 拿 403。现在
`build-telemetry-image.sh` 本地交叉编译静态二进制，`demoapp.Dockerfile`
以已有的 `kubestasis-demoapp:v1-bench` 为底座只换 `/demoapp`，
启动参数、非 root 用户、CA 证书都继承，零网络依赖。docker-desktop 这类
直接用本地镜像的集群不用再 `kind load`。

## 5. 边界（写死，避免下次自己骗自己）

1. **D2a 的 11 轮不回填**。当时没有事件流，协议 §5.1 的数据契约也不含时间戳；
   对着历史目录跑 `--dir` 会逐轮打印「无 telemetry 数据，跳过」并退出 0。
   [d2a-results.md §5](d2a-results.md) 的聚合数一个不动。
2. **burst loadgen 的日志取不到**。600s 时它被撤到 0 副本，Pod 删除后
   `kubectl logs deploy/...` 返回空，沿用 v1 的已知限制；稳态 loadgen 全程在，
   事件流完整。别把「burst 0 条」读成「burst 没有失败」。
3. **Pod 终止事件是 best-effort**。Kubernetes Event 默认保留 1h，19 分钟的轮次
   够用；但事件可能被聚合压缩（同一reason 多条合一条），所以它是时刻线索，
   不是精确的 Pod 生命周期账本。要精确得在采集循环里 watch Pod，那是另一次改造。
4. **缩容时刻是代理**。CSV 每 5s 采一次 `replicas`，下降点最多滞后 5s；
   真正的决策时刻在 `kubestasis_scaling_decisions_total` 里，本契约没读它。
5. **不做检验**。本节所有输出都是描述统计；按协议 §5.4，D2a 只登记了 §4 的
   副本-分钟符号检验，不事后给失败请求补 p 值。

## 6. 已验证与下一步

pilot 三轮（2026-12-04）把这条链路在真集群里跑通了：3 轮全部 VALID，事件数与
累计 `fail` 逐轮相等，Pod 终止事件与缩容点对得上。结果见
[telemetry-pilot-results.md](telemetry-pilot-results.md)。

它带回两个改动口径的发现。失败几乎全在预热期和突发#1 扩容期，缩容窗口里
443 条失败只有 1 条；轮末累计 `fail` 把采集窗口前的预热期算进去了。

统计段已经定稿，写在 [stabilization-sweep.md §5](stabilization-sweep.md)：窗口内
失败数是 `0 <= t <= meta.duration` 的条数，预热期 `t < 0` 单独列作诊断项，不进
判定线。切分放在分析侧，由 `hack/d2a_failalign.py --scope` 实现，`sweep_analyze.py`
直接调它。采集起点不动，D2a 11 轮和 pilot 3 轮的产物格式保持原样。按这个口径
复算 pilot，KS 两轮 87 / 120、CV 0.225；D2a 原口径五轮 CV 0.904。

稳定窗口扫描协议 [stabilization-sweep.md](stabilization-sweep.md) 已入库，首轮
采集前：5 个水平 0 / 30 / 60 / 120 / 300、控制变量全固定、HPA 同批 3 轮锚点、
判废 9 条、判定线与补轮规则都先于数据。G3 触发线从「误缩容 ≥ 2」改用失败请求，
D2a 实测误缩容 0 而失败请求高得离谱，原来那条线选错了指标。`hack/benchmark.sh`
为此加了 `--window`，只往临时清单注入 `scaleDownStabilizationSeconds` 并把值写进
meta，不传时行为不变。协议尚未采集，采集必须连续轮询后台任务（run-04 挂起截断
的教训）。
