#!/usr/bin/env bash
# D2a 单臂压测编排（d2a-protocol.md §5.1）。
#
# 与双组版（run1–run5，见 git 历史 565b0fb 的 hack/benchmark.sh）的差异：
#   - 每轮只部署一个臂（--arm hpa 或 --arm ks），另一臂的 Deployment/HPA/App/loadgen
#     不存在，单臂独占节点 CPU——消除 variance-precheck 指出的组间 CPU 争抢污染。
#   - 每轮开始前删除整个 bench 命名空间并重部署（§1 清场：迟滞/冷却/稳定窗口
#     状态归零，Prometheus TSDB 重置，rate 计数从零）。
#   - 输出长表 CSV：run_id,arm,ts,phase,replicas,desired,cpu_m,qps（§5.1 契约，
#     供 hack/d2a_analyze.py 聚合与机器判废）。
#
# 时间线（秒），与主报告 §1 完全一致，挂钟驱动：
#   0-120    基线流量（稳态 loadgen 12 QPS）
#   120-360  突发 #1（burst loadgen 拉到 1 → +150 QPS）
#   360-480  空闲 #1
#   480-600  突发 #2
#   600-1140 空闲 #2（HPA 300s 稳定窗口 vs KubeStasis 冷却+渐进+稳定窗口）
#
# 用法：hack/benchmark.sh --arm hpa --run-id 01 --pair 1
#       hack/benchmark.sh --arm ks  --run-id 02 --pair 1 [--out docs/benchmark/d2a] [--duration 1140]
#       hack/benchmark.sh --arm ks  --run-id 01 --pair 1 --telemetry \
#           --demoapp-image kubestasis-demoapp:v2-telemetry   # 下一份协议用
#       hack/benchmark.sh --arm ks  --run-id S30-1 --pair 1 --window 30 \
#           --telemetry --demoapp-image kubestasis-demoapp:v2-telemetry \
#           --out docs/benchmark/stabilization-sweep
#
# 2026-12-04 新增 --telemetry：轮末额外落盘逐条失败事件与 Pod 终止事件，供
# hack/d2a_failalign.py 对齐（契约见 docs/benchmark/failure-telemetry.md）。
# 2026-12-05 新增 --window：仅 KS 臂可用，往临时清单的 App spec.scaling 注入
# scaleDownStabilizationSeconds，并把值写进 meta 供扫描协议的第 9 条判废比对
# （见 docs/benchmark/stabilization-sweep.md）。
# **两个开关都不带时行为与 D2a 的 11 轮完全一致**，已封板的历史数据不回填。
# 不传 --window 时 meta 一个字段都不多写，CRD 默认值 60s 原样生效。
#
# 注意：不用 set -e —— 采集循环里单次 kubectl 失败（metrics 瞬时缺数、
# port-forward 抖动）不该中断整轮 19 分钟的压测，缺值按 0 记。
set -uo pipefail

NS=bench
ARM=""
RUN_ID=""
PAIR=""
BACKUP=0
OUT_DIR=docs/benchmark/d2a
DURATION=1140
DEMOAPP_IMAGE=kubestasis-demoapp:v1-bench
TELEMETRY=0
WINDOW=""

while [[ $# -gt 0 ]]; do
  case $1 in
    --arm) ARM=$2; shift 2 ;;
    --run-id) RUN_ID=$2; shift 2 ;;
    --pair) PAIR=$2; shift 2 ;;
    --backup) BACKUP=1; shift ;;
    --out) OUT_DIR=$2; shift 2 ;;
    --duration) DURATION=$2; shift 2 ;;
    --telemetry) TELEMETRY=1; shift ;;
    --demoapp-image) DEMOAPP_IMAGE=$2; shift 2 ;;
    --window) WINDOW=$2; shift 2 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
done

[[ "$ARM" == "hpa" || "$ARM" == "ks" ]] || { echo "用法: hack/benchmark.sh --arm hpa|ks --run-id NN --pair N" >&2; exit 2; }
[[ -n "$RUN_ID" ]] || { echo "--run-id 必填（两位数字，如 01）" >&2; exit 2; }
[[ -n "$PAIR" ]] || { echo "--pair 必填（协议 §3 配对编号 1-5，备用轮填补的配对号）" >&2; exit 2; }
# --window 只改 KS 臂的 App spec，HPA 臂没有这个字段；给 HPA 传值说明调用错了。
if [[ -n "$WINDOW" ]]; then
  [[ "$ARM" == "ks" ]] || { echo "--window 只允许 KS 臂（HPA 没有 scaleDownStabilizationSeconds）" >&2; exit 2; }
  [[ "$WINDOW" =~ ^[0-9]+$ ]] && (( 10#$WINDOW <= 3600 )) || {
    echo "--window 必须是 0..3600 的整数（CRD Maximum=3600）" >&2; exit 2; }
fi
# awk 的 gsub 替换串里 & 和 \ 有特殊含义，镜像名限成安全字符集。
[[ "$DEMOAPP_IMAGE" =~ ^[A-Za-z0-9._:/-]+$ ]] || {
  echo "--demoapp-image 只允许 [A-Za-z0-9._:/-]" >&2; exit 2; }

HERE=$(cd "$(dirname "$0")" && pwd)
DEPLOY="$HERE/../deploy/benchmark"
mkdir -p "$OUT_DIR"
CSV="$OUT_DIR/run-$RUN_ID.csv"
META="$OUT_DIR/run-$RUN_ID.meta.txt"

log() { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }

# 统一的退出清理：port-forward 子进程 + 临时清单目录。原先只有 port-forward 的
# 单点 trap，加 --demoapp-image 的临时清单后会被覆盖，索性合并成一个。
PF_PID=0
TMP_MANIFESTS=""
cleanup() {
  [[ "$PF_PID" != "0" ]] && kill "$PF_PID" 2>/dev/null || true
  [[ -n "$TMP_MANIFESTS" ]] && rm -rf "$TMP_MANIFESTS" || true
}
trap cleanup EXIT

GIT_COMMIT=$(git -C "$HERE/.." rev-parse HEAD 2>/dev/null || echo unknown)
CTRL_IMAGE_ID=$(kubectl -n kubestasis-d2a get pod -l app=d2a-controller \
  -o jsonpath='{.items[0].status.containerStatuses[0].imageID}' 2>/dev/null || echo unknown)

# ---------------- 清场（§1：每轮删命名空间重部署） ----------------
if kubectl get ns "$NS" >/dev/null 2>&1; then
  log "清场：删除命名空间 $NS（App finalizer 由 d2a-controller 放行）"
  kubectl delete ns "$NS" --wait=false >/dev/null 2>&1
  for _ in $(seq 1 90); do
    kubectl get ns "$NS" >/dev/null 2>&1 || break
    sleep 2
  done
  kubectl get ns "$NS" >/dev/null 2>&1 && { echo "清场超时：$NS 未消失" >&2; exit 1; }
fi

# ---------------- 部署本臂 ----------------
# 换负载镜像时不改仓库里的 arm-*.yaml：sed 到临时目录再 apply，
# D2a 的清单保持 726580b 时的原样，历史轮的可复现性不受影响。
log "部署 base + arm-$ARM（负载镜像 $DEMOAPP_IMAGE，缩容稳定窗口 ${WINDOW:-CRD 默认 60s}）"
APPLY_BASE="$DEPLOY/base.yaml"
APPLY_ARM="$DEPLOY/arm-$ARM.yaml"
if [[ "$DEMOAPP_IMAGE" != "kubestasis-demoapp:v1-bench" || -n "$WINDOW" ]]; then
  # 用相对 cwd 的模板：宿主把 rm 包装成 safe-delete，mktemp -d 默认的
# C:\...\Temp/tmp.xxx 绝对路径会报 SAFE_DELETE_INVALID_PATH（embedded drive
# prefix），清理虽被 || true 兜住、不影响数据，但每轮 stderr 都留一行噪声。
# 相对路径同样在退出时删掉，28 轮扫描跑完后统一修，不改采集行为与产物格式。
TMP_MANIFESTS=$(mktemp -d ./.bench-manifests.XXXXXX)
  sed "s|kubestasis-demoapp:v1-bench|${DEMOAPP_IMAGE}|g" "$APPLY_BASE" > "$TMP_MANIFESTS/base.yaml"
  # 一次 awk 做完镜像替换与窗口注入：在 App 的 "  scaling:" 行后插一行，
  # 缩进 4 空格与同级字段对齐。不用 sed 的 a\ 是因为 GNU/BSD 语法不一致。
  # 仓库里的 arm-*.yaml 保持原样，D2a 的历史轮仍可复现。
  awk -v img="$DEMOAPP_IMAGE" -v w="$WINDOW" '
    { gsub(/kubestasis-demoapp:v1-bench/, img); print }
    /^  scaling:$/ { if (w != "") print "    scaleDownStabilizationSeconds: " w }
  ' "$APPLY_ARM" > "$TMP_MANIFESTS/arm.yaml"
  APPLY_BASE="$TMP_MANIFESTS/base.yaml"
  APPLY_ARM="$TMP_MANIFESTS/arm.yaml"
fi
kubectl apply -f "$APPLY_BASE" -f "$APPLY_ARM" >/dev/null || { echo "apply 失败" >&2; exit 1; }

wait_ready() { # deployment 名
  for _ in $(seq 1 60); do
    local r
    r=$(kubectl -n "$NS" get deploy "$1" -o jsonpath='{.status.readyReplicas}' 2>/dev/null || echo 0)
    [[ "$r" -ge 1 ]] && return 0
    sleep 2
  done
  echo "就绪超时：deployment/$1" >&2; exit 1
}
wait_ready prometheus
wait_ready loadgen-steady-$ARM

if [[ "$ARM" == "hpa" ]]; then
  wait_ready bench-hpa
  APP_LABEL=bench-hpa
else
  # App 的 Available condition 为 True 才算 KS 臂可用（controller 已接管并建出
  # Deployment；status 里没有 availableReplicas 字段，就绪信息在 currentReplicas
  # + conditions 里——冒烟轮抓到过这个字段名写错）
  for _ in $(seq 1 90); do
    r=$(kubectl -n "$NS" get app bench-ks \
      -o jsonpath='{.status.conditions[?(@.type=="Available")].status}' 2>/dev/null || true)
    [[ "$r" == "True" ]] && break
    sleep 2
  done
  [[ "$r" == "True" ]] || { echo "就绪超时：app/bench-ks Available" >&2; exit 1; }
  wait_ready bench-ks
  APP_LABEL=bench-ks
fi

# ---------------- 信号通路就绪探测 ----------------
# Prometheus 15s 抓取一轮 + rate[1m] 需要 2 个点：等稳态 12 QPS 真的出现在查询里，
# 避免把"信号尚未可达"的几十秒算进基线（它不触发判废，但会污染扩容响应口径）。
PF_PORT=19090
if ! curl -s --max-time 2 "http://127.0.0.1:${PF_PORT}/-/ready" >/dev/null 2>&1; then
  kubectl -n "$NS" port-forward svc/prometheus ${PF_PORT}:9090 >/dev/null 2>&1 &
  PF_PID=$!
  for _ in $(seq 1 30); do
    curl -s --max-time 1 "http://127.0.0.1:${PF_PORT}/-/ready" >/dev/null 2>&1 && break
    sleep 1
  done
fi

qps_now() {
  curl -s -G --max-time 3 "http://127.0.0.1:${PF_PORT}/api/v1/query" \
    --data-urlencode "query=sum(rate(http_requests_total{app=\"${APP_LABEL}\",namespace=\"${NS}\"}[1m]))" 2>/dev/null \
    | python -c "import json,sys
d=json.load(sys.stdin)
r=d['data']['result']
print('%.1f' % float(r[0]['value'][1]) if r else '0')" 2>/dev/null || echo 0
}
for _ in $(seq 1 45); do
  q=$(qps_now); [[ "$(python -c "print(1 if float('$q' or 0) > 0 else 0)" 2>/dev/null || echo 0)" == "1" ]] && break
  sleep 2
done

# ---------------- 采集（列结构 = §5.1 长表契约） ----------------
val_or_zero() { local v; v=$("$@" 2>/dev/null || true); echo "${v:-0}"; }
hpa_cur()  { val_or_zero kubectl get hpa bench-hpa -n "$NS" -o jsonpath='{.status.currentReplicas}'; }
hpa_des()  { val_or_zero kubectl get hpa bench-hpa -n "$NS" -o jsonpath='{.status.desiredReplicas}'; }
ks_spec()  { val_or_zero kubectl get app bench-ks -n "$NS" -o jsonpath='{.spec.replicas}'; }
ks_ready() { val_or_zero kubectl get app bench-ks -n "$NS" -o jsonpath='{.status.currentReplicas}'; }

# CPU 毫核：本臂 Pod 前缀求和（metrics-server 数据）
cpu_m() {
  kubectl top pods -n "$NS" --no-headers 2>/dev/null \
    | awk -v p="bench-$ARM" '$1 ~ "^"p {gsub("m","",$2); s+=$2} END {printf "%d", s+0}'
}

scale_burst() {
  kubectl -n "$NS" scale deploy/loadgen-burst-$ARM --replicas="$1" >/dev/null
  log "burst loadgen -> $1"
}

echo "run_id,arm,ts,phase,replicas,desired,cpu_m,qps" > "$CSV"
{
  echo "run_id=$RUN_ID"
  echo "arm=$ARM"
  echo "pair=$PAIR"
  [[ "$BACKUP" == "1" ]] && echo "backup=true"
  echo "git_commit=$GIT_COMMIT"
  echo "controller_image_id=$CTRL_IMAGE_ID"
  echo "started_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "duration=$DURATION"
} > "$META"
log "run-$RUN_ID ($ARM) 开始：${DURATION}s -> $CSV（controller ${CTRL_IMAGE_ID:0:19}@${GIT_COMMIT:0:7}）"

# 时间轴用**挂钟**（SECONDS）驱动，不用循环计数器：一轮采样要 5-7 秒，
# 计数器会把 19 分钟的压测拉成 35 分钟（run2 前的教训），而 HPA 的
# scaleDown stabilization 是真实时间（300s）——拉伸的时间轴会毁掉对比。
START=$SECONDS
fired=" "
while :; do
  t=$((SECONDS - START))
  (( t > DURATION )) && break

  # 到点触发一次负载切换（t 可能跨过边界，用"已触发"集合去重）
  for ev in 120 360 480 600; do
    [[ " $fired " == *" $ev "* ]] && continue
    if (( t >= ev )); then
      case $ev in
        120 | 480) scale_burst 1 ;;
        360 | 600) scale_burst 0 ;;
      esac
      fired="$fired $ev"
    fi
  done

  if   (( t < 120 )); then label=baseline
  elif (( t < 360 )); then label=burst1
  elif (( t < 480 )); then label=idle1
  elif (( t < 600 )); then label=burst2
  else                     label=idle2
  fi

  if [[ "$ARM" == "hpa" ]]; then
    replicas=$(hpa_cur); desired=$(hpa_des)
  else
    replicas=$(ks_ready); desired=$(ks_spec)
  fi
  printf '%s,%s,%d,%s,%s,%s,%s,%s\n' \
    "$RUN_ID" "$ARM" "$t" "$label" "$replicas" "$desired" "$(cpu_m)" "$(qps_now)" >> "$CSV"

  if (( t % 60 < 5 )); then
    log "t=${t}s phase=${label} replicas=$replicas qps=$(qps_now)"
  fi

  # 对齐到下一个 5 秒边界（采样本身耗时已超过就立即进下一轮）
  next=$(( (t / 5 + 1) * 5 ))
  while (( SECONDS - START < next )); do sleep 0.3; done
done

# ---------------- 轮末一次性指标（loadgen 失败数，§2 次指标） ----------------
log "run-$RUN_ID 采集结束，抓 loadgen 失败数"
{
  echo "finished_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "demoapp_image=$DEMOAPP_IMAGE"
  echo "telemetry=$TELEMETRY"
  # 不传 --window 时一个字段都不多写：D2a 的 11 轮和 pilot 的 3 轮产物格式不变。
  if [[ -n "$WINDOW" ]]; then echo "window_seconds=$WINDOW"; fi
  for lg in loadgen-steady-$ARM loadgen-burst-$ARM; do
    stats=$(kubectl -n "$NS" logs deploy/$lg --tail=200 2>/dev/null | grep 'loadgen stats' | tail -1)
    echo "loadgen_${lg}=${stats}"
  done
} >> "$META"

# --telemetry：逐条失败事件 + Pod 终止事件落盘（契约见 failure-telemetry.md）。
# 不带开关时这一段完全不执行，D2a 的 11 轮产物格式保持原样。
if (( TELEMETRY )); then
  FAIL_JSONL="$OUT_DIR/run-$RUN_ID.failures.jsonl"
  POD_EVENTS="$OUT_DIR/run-$RUN_ID.pod-events.json"
  : > "$FAIL_JSONL"
  for lg in loadgen-steady-$ARM loadgen-burst-$ARM; do
    # 不加 --tail：逐条事件流要全量；burst loadgen 在 600s 撤到 0 副本后
    # Pod 已删，kubectl logs 取不到（沿用 v1 的已知限制，记 0 条即可）。
    kubectl -n "$NS" logs deploy/$lg 2>/dev/null \
      | grep '^LOADGEN_FAIL ' | sed 's/^LOADGEN_FAIL //' >> "$FAIL_JSONL" || true
  done
  kubectl -n "$NS" get events -o json > "$POD_EVENTS" 2>/dev/null || echo '{}' > "$POD_EVENTS"
  N_FAIL=$(wc -l < "$FAIL_JSONL" | tr -d ' ')
  {
    echo "failures_file=$(basename "$FAIL_JSONL")"
    echo "failures_events=$N_FAIL"
    echo "pod_events_file=$(basename "$POD_EVENTS")"
  } >> "$META"
  log "telemetry: $N_FAIL 条失败事件 -> $(basename "$FAIL_JSONL")"
fi

log "run-$RUN_ID 完成：$CSV / $META"
