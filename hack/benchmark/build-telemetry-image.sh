#!/usr/bin/env bash
# 构建 kubestasis-demoapp:v2-telemetry（离线路径）。
#
# 2026-12-04 踩过的两个坑：BuildKit 的 # syntax 行会去第三方加速节点拉
# docker/dockerfile:1 frontend 拿 403；gcr.io/distroless 在本机无 HTTPS 代理
# 直接超时。所以改成：本地交叉编译静态二进制， docker build 只把它换进
# 已有的 v1-bench 底座，零网络依赖。
#
# 用法：bash hack/benchmark/build-telemetry-image.sh
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
BUILD_DIR="$ROOT/.telemetry-build"
trap 'rm -rf "$BUILD_DIR"' EXIT
mkdir -p "$BUILD_DIR"

echo "交叉编译 demoapp (linux/amd64, 静态)..."
(cd "$ROOT" && CGO_ENABLED=0 GOOS=linux GOARCH=amd64 \
  go build -trimpath -ldflags="-s -w" -o "$BUILD_DIR/demoapp" ./cmd/demoapp)
cp "$HERE/demoapp.Dockerfile" "$BUILD_DIR/Dockerfile"

echo "构建镜像（FROM kubestasis-demoapp:v1-bench，不拉外网）..."
docker build -f "$BUILD_DIR/Dockerfile" -t kubestasis-demoapp:v2-telemetry "$BUILD_DIR"

echo "完成："
docker images kubestasis-demoapp:v2-telemetry
