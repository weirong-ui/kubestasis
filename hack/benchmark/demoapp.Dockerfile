# demoapp 专用镜像（压测里的被压服务 + 负载发生器）。
#
# 由 hack/benchmark/build-telemetry-image.sh 调用：脚本先交叉编译出静态
# demoapp 二进制放进构建上下文，本文件只把它换进 v1-bench 底座。
# 以本地已有的 kubestasis-demoapp:v1-bench 为 FROM，零网络依赖；启动参数、
# 非 root 用户、CA 证书全部继承，行为口径与 D2a 一致。
#
# 2026-12-04：原先的多阶段版（golang:1.22 + gcr.io/distroless）在本机拉不到
# 基础镜像（gcr.io 无代理、docker/dockerfile frontend 被加速节点 403），换成
# 这条离线路径。服务端 handler 一行没改，只换了 -loadgen 分支。

FROM kubestasis-demoapp:v1-bench
COPY --chmod=755 demoapp /demoapp
