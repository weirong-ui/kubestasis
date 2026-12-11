# 从零复算与重跑

这份文档讲两件事：把仓库里的数字自己算出来，以及重新采集一轮要准备什么。它不新增实验、不改判定线、不回填历史产物。D2a 和稳定窗口扫描各自绑定自己的采集提交，重跑得到的是新数据，不能拿去覆盖归档。

## 先分清三件事

复算：读 `docs/benchmark/` 下已归档的 CSV 和 meta，重算报告数字。不需要集群，几分钟。

重跑：按协议重新采集一轮，需要能跑完 1140 秒时间线的集群，产物落在新目录。

判定：结论以归档的判定线为准。重跑结果不自动改写 README、STATUS 或任何结果文档。

## 一、只读复算

以下命令在仓库根目录跑，只读归档，不写文件，实测能对上报告里的数字。

```bash
# v1 宽表（双组同跑，data.csv）
python hack/benchmark_report.py docs/benchmark/data.csv
python hack/d2a_analyze.py --wide docs/benchmark/data.csv
python hack/d2a_acceptance.py

# D2a 的 11 轮
python hack/d2a_analyze.py --runs docs/benchmark/d2a
python hack/d2a_analyze.py --failures docs/benchmark/d2a

# 遥测 pilot（窗口内失败数口径）
python hack/d2a_failalign.py --dir docs/benchmark/telemetry-pilot --scope

# 稳定窗口扫描的 28 轮
python hack/sweep_analyze.py --dir docs/benchmark/stabilization-sweep

# 自测与文档守卫
python hack/d2a_failalign.py --selftest
python hack/sweep_analyze.py --selftest
python hack/doc_consistency.py
```

`hack/d2a_acceptance.py` 是 D2a 协议 §5.3 的验收线：它断言新分析脚本对 v1 宽表重算的 8 项指标加吞吐/CPU 对照，与 `hack/benchmark_report.py` 逐项一致。这条验收的提交 `045027c` 早于首轮 D2a 数据落盘，记在协议 §11。

`d2a_analyze.py --runs` 打印每轮的 VALID/INVALID 和判废原因、5 个配对差、k/5 以及协议规定的措辞。判废规则写在脚本里，人不能推翻（协议 §6）。`sweep_analyze.py` 只做分组描述和两条极差阈值的机械比对，不检验、不补 p 值。

## 二、重新采集一轮

### 前置条件

| 项 | 值 | 出处 |
|---|---|---|
| 集群 | docker-desktop 单节点 v1.36.1 | d2a-protocol.md §1、d2a-results.md §1 |
| 指标组件 | metrics-server（HPA 读 CPU 指标）+ Prometheus（`deploy/benchmark/base.yaml` 带） | 同上 |
| CRD | `make install`，即 `kubectl apply -k config/crd` | Makefile |
| controller | 按 `deploy/benchmark/controller.yaml` 部署，本地镜像 `kubestasis:d2a`，不启 webhook | 该文件头部注释、d2a-results.md §1 |
| 负载镜像 | `kubestasis-demoapp:v1-bench`（`CPU_SPIN_MS=8`，250m/500m）；带遥测的轮用 `v2-telemetry` | 协议 §1、failure-telemetry.md §4 |
| 时间 | 一轮 1140s（19 分钟）加清场约 8 分钟 | d2a-protocol.md §10 |

controller 镜像用 `make docker-build IMG=kubestasis:d2a` 构建，启动参数在该清单里：`--prometheus-url=http://prometheus.bench.svc:9090 --prometheus-window=5m --heal-cooldown=3m --leader-elect`，不带 `--enable-webhook`。负载镜像按 `deploy/demoapp/Dockerfile` 构建，构建上下文是仓库根目录，tag 用协议锁定的那个；kind 集群还要把镜像 load 进去，docker-desktop 直接用本地镜像。`v2-telemetry` 走 `bash hack/benchmark/build-telemetry-image.sh` 的离线路径，说明见 failure-telemetry.md §4。

README「快速开始」写的 Kubernetes 1.28+ 是跑通功能的门槛，不是复现实验的锁定环境。换发行版或版本跑出来的东西可以反馈，但不能跟归档数字直接比。

### 命令

```bash
# D2a 形态：成对跑，一臂一轮，--out 指向新目录
bash hack/benchmark.sh --arm hpa --run-id 01 --pair 1 --out docs/benchmark/my-run
bash hack/benchmark.sh --arm ks  --run-id 02 --pair 1 --out docs/benchmark/my-run

# 稳定窗口扫描形态：--window 只给 KS 臂，HPA 臂作锚点
bash hack/benchmark.sh --arm ks --run-id S30-1 --pair 1 --window 30 \
  --telemetry --demoapp-image kubestasis-demoapp:v2-telemetry \
  --out docs/benchmark/my-sweep
```

`--pair` 必填。D2a 是 1..5 的配对号，扫描里只作记录、不做配对差。`--window` 只改 KS 臂的 App spec，注入 `scaleDownStabilizationSeconds`，值写进 meta 供判废规则 #9 比对；不带这个开关时 CRD 默认 60s 原样生效。`--telemetry` 和 `--demoapp-image` 是 2026-12-04 之后新增的采集开关，只对加开关的新轮生效，D2a 的 11 轮不回填。

每轮产出 `run-<id>.csv` 和 `run-<id>.meta.txt`；加遥测时多一份 `.failures.jsonl` 和 `.pod-events.json`。meta 里是脚本现写的 git commit、controller 镜像 id、起止时间、时长、负载镜像、开关和窗口值，不手填。

### 会动到什么

脚本每轮开头删掉整个 `bench` 命名空间并重部署，里面原有的东西都会没。它占用本机 19090 端口做 Prometheus port-forward，在仓库根建 `.bench-manifests.XXXXXX` 临时目录，退出时清掉。别在跑着别的东西的集群上执行。`--out` 给新目录，不要指向 `d2a/`、`stabilization-sweep/` 或 `telemetry-pilot/`。

## 三、复现时别踩的坑

事件条数数不出扩容次数。EventRecorder 把 reason 和 message 相同的事件聚合成一条，`kubectl get events` 永远只返回一行。ha-verification.md §五 因此改成读 `kubestasis_scaling_decisions_total`。

复位和 spec 回写会打架。看到扩容事件立刻把 `spec.replicas` 改回 1，控制器同一轮正在写回 2，复位会被覆盖，一条事件都不产生。要等 `status.observedGeneration` 追上 `metadata.generation` 再动（ha-verification.md §五）。

判定式自己会打架。H1 初版写「holder 指向已删 Pod 超过一个采样周期即失败」，和 H2 允许 45s 接管自相矛盾；按初版跑的那轮判红，留在 `docs/lab/` 没删，判定式随后改掉（ha-verification.md §三）。

别照抄 v1 报告 §5 的复现命令。那里写的 `deploy/benchmark/benchmark.yaml` 和 `benchmark.sh data.csv 1140` 属于双组同跑时代，脚本改成单臂后不再适用，清单也已拆成 `base.yaml` / `arm-*.yaml` / `controller.yaml` 三份。核对 v1 数字用上面的只读复算。

时间轴是挂钟驱动的，别改成循环计数器。run2 之前那版把 19 分钟的压测拉成 35 分钟，而 HPA 的 300s 缩容稳定窗口是真实时间，拉伸后对比就毁了（`hack/benchmark.sh` 采集段注释）。

Windows 上别给 `--out` 传绝对路径。宿主把 `rm` 包装成 safe-delete，脚本里 `mktemp -d` 已经改成仓库内相对路径；输出目录跟着用相对路径最省事。

## 四、哪些不改

`docs/benchmark/` 下的 CSV、meta、协议、结果文档，以及 `hack/` 里脚本的阈值、判废规则和统计段切分。README、STATUS、DESIGN 里带数字、版本、结论的段落，徽章用例数和 STATUS 台账。D2a 的 11 轮不带 telemetry 和 window 字段，扫描轮带，两边不互相回填。

复算结果和归档对不上时，先核集群版本、负载镜像、controller 镜像 digest 和 git commit，再核采样有没有中断。把偏差写进新文档，别改归档。
