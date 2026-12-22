# DecisionSink 逐轮采集

控制器的两个采集参数默认为空，此时不创建文件和后台任务。以下测试只用内存客户端和临时文件。

```bash
go test -count=1 ./internal/decisionsink ./internal/controller
go test -race -count=1 ./internal/decisionsink ./internal/controller
```

## 启用条件

- 在隔离环境中为控制器提供 `--decision-file=/private/run-01.jsonl`、`--decision-run=run-01` 和由 Downward API 的 `metadata.uid` 注入的 `POD_UID`。不修改现有部署清单或 RBAC。每个进程使用独立的新文件。重启时也需新路径，旧文件不会被覆盖。
- 使用干净 Git 工作树中的 `go build -buildvcs=true ./cmd` 构建（可用 `-o` 指定文件名）。Docker 构建上下文没有 Git 历史，需在干净源码上传入 `--build-arg VCS_REF="$(git rev-parse HEAD)"`。发布工作流传入提交号。启用时缺少身份、构建版本或可写新文件会拒绝启动。构建号用于选择复算版本，仍应另存镜像摘要和来源。
- 目录权限只授给控制器，文件以 `0600` 独占新建。文件包括对象标识、配置的指标目标和时钟，按敏感实验数据管理。采集器不导出整个 App、环境变量、原始错误、事件描述或 Prometheus 响应。没有文件轮转，采集前应规划磁盘配额和结束条件。

## 一行代表什么

每个正常返回的 Reconcile 尝试提交一行 v1 JSON。进程内入队时分配从 1 开始的 `seq`，`instance` 包含 Pod UID 和每次启动生成的随机标识。记录初次读取的 App 命名空间、名称、UID 和资源版本。取不到 App 时只有请求中的名称和命名空间。

- `at` 为 Decide 使用的 UTC 时间。未做决策时为调和开始时间，`evaluated=false`，由 `path` 区分读取、删除、补 finalizer、检查健康等分支。`finished_at` 为本轮返回后提交前的时钟。并发调和的入队顺序可能与开始时间顺序不同。
- `input` 复制当时的有效策略、期望副本和历史计时。`votes` 保留来源每次实际返回的顺序，同类型也分开计数。弃权的 `want` 是 null。只读观察，不重查指标或回读对象。
- `result` 分别记录低负载计时、冷却预写、副本 Apply 和最终状态写入的步骤结果。Apply 包括读最新对象和冲突重试。成功时 `write_versions` 取自最终响应。`returned_error` 是控制器返回的错误标志，冲突转为重排时步骤仍可为 failed。这里没有覆盖其他资源的全部写入。回执无法证明 Pod 已就绪。

## 如何判断记录是否完整

后台协程串行编码并写出。队列最多积压 256 行，满时新记录丢弃，下一条入队记录的 `dropped` 报告期间丢弃量。写失败时立即记错误并停止追加，防止后续行与残行拼接。控制器继续调和。正常关停等待队列排空并记录汇总。应保存关停日志，同时核对文件行数与序号。

`Submitted = Written + Dropped + Failed`，其中 `TrailingDrops` 是 Dropped 中没有后续行可携带的部分。写失败、关闭失败、缺少关停汇总、强杀或断电都可能留下缺口。没有每行 fsync 保证。需要另用只读 API 观测来核对持久化状态。
