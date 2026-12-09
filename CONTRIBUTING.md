# 给 KubeStasis 提 issue 和 PR

这是个人的实现研究项目，主线已经封板。核心资产是 `docs/benchmark/` 下的实验数据、meta、判定线，以及 README、docs/STATUS.md、docs/DESIGN.md 里带版本限定的结论。这几类内容不通过外部 PR 修改。

## 什么欢迎

按 README「快速开始」在别的环境跑一遍，把结果反馈回来。README 里列的是 Kubernetes 1.28+、kind / minikube / Docker Desktop；换成别的发行版、别的版本，或者 Windows 这类没有 make 的环境，跑通或跑挂都有用。跑挂用现有的「快速开始跑不通」模板，写清卡在哪一步、环境版本，附上 `kubectl get events` 的输出。

文档里的错字、失效链接、示例命令和实际对不上的地方。`charts/kubestasis/README.md` 的 values 参数说明，以及 `hack/` 下工具脚本对异常输入的报错提示，也可以提，前提是不动统计口径、判定线和产物格式。

选型、为什么这样做、想拿它练手这类问题放 Discussions，别开 issue。

## 什么不碰

- `docs/benchmark/` 下的 CSV、meta、判定线、协议和结果文档，包括 `hack/d2a_*.py`、`hack/sweep_analyze.py` 里的阈值、判废规则和统计段切分。
- README、docs/STATUS.md、docs/DESIGN.md 里带数字、版本、结论、"当前 main" 的段落。D2a 和稳定窗口扫描各自绑定自己的采集提交，不要合并，也不要去掉版本限定。
- 徽章用例数、STATUS 台账、`hack/doc_consistency.py`。这几处是同一个事实源，CI 会比对。加了 Go 测试用例的话，README 徽章和 STATUS 的分解要一起改，否则 build 门会红。
- 控制器行为、CRD schema、Admission Webhook 逻辑。

Kyverno 集群实测、CRD conversion、D2b、pre-write 对照实验都还没开，也不在征集范围内。想做先开 issue 讨论，别直接提 PR。

## 提 PR 前跑一遍

CI 有 docs、build、envtest、e2e、chart、image 六道门，全部要绿。本地能跑的：

```bash
gofmt -l ./api ./cmd ./internal ./pkg ./test   # 有输出就先 gofmt -w
go vet ./...
go build ./...
go test ./...
python hack/doc_consistency.py
bash hack/lab/check.sh
python hack/d2a_failalign.py --selftest
python hack/sweep_analyze.py --selftest
```

`go test -race -count=1 ./internal/... ./pkg/...` 需要 gcc。Windows 本机没有 CGO 和 gcc 时跑不了，交给 CI，别因此跳过。

PR 保持一个主题，别顺手改上面列的那些段落。改动涉及命令、路径、版本号时，把在什么环境验证过写进描述。

许可证沿用仓库根目录的 LICENSE。
