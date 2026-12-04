# syntax=docker/dockerfile:1
# demoapp 专用镜像（压测里的被压服务 + 负载发生器）。
#
# 主 Dockerfile 只编 controller（./cmd -> /kubestasis），编不出 demoapp；
# 历史上 v1-bench 是手工构建的，没有可复现的构建文件。2026-12-04 补上这份，
# 让 v2-telemetry 镜像的"逐条失败事件"能力有据可查：
#   docker build -f hack/benchmark/demoapp.Dockerfile -t kubestasis-demoapp:v2-telemetry .
#   kind load docker-image kubestasis-demoapp:v2-telemetry
#
# demoapp 只用标准库；仍拷 go.mod/go.sum 是为了版本口径与主仓库一致。

FROM golang:1.22 AS builder
ARG TARGETOS=linux
ARG TARGETARCH=amd64
WORKDIR /workspace
COPY go.mod go.sum ./
RUN go mod download
COPY cmd/demoapp/ cmd/demoapp/
RUN CGO_ENABLED=0 GOOS=${TARGETOS} GOARCH=${TARGETARCH} \
    go build -trimpath -ldflags="-s -w" -o /demoapp ./cmd/demoapp

FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=builder /demoapp /demoapp
USER 65532:65532
ENTRYPOINT ["/demoapp"]
