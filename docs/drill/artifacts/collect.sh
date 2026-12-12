#!/usr/bin/env bash
# 三节点故障演练采集脚本（在 control-plane 上运行，走内网 apiserver）
# 只读取集群状态；采样时长固定，到点自动收尾并落证据。
set -uo pipefail

NS=kubestasis-drill
RELEASE=drill
APP=drill-app
OUT=${OUT:-/home/ubuntu/drill/artifacts}
DUR=${DUR:-780}
K="kubectl --request-timeout=5s"

rm -rf "$OUT"
mkdir -p "$OUT"
echo "started_at=$(date -u +%FT%TZ)" > "$OUT/meta.txt"
echo "duration_s=$DUR" >> "$OUT/meta.txt"
echo "ts_ms,holder_pod,holder_exists,replicas,current_replicas,pods" > "$OUT/samples.csv"
echo "ts_ms,pod,decisions_total,scaleup_total" > "$OUT/metrics.csv"
echo "ts_ms,node,ready,manager_pods" > "$OUT/nodes.csv"
: > "$OUT/injections.txt"

now_ms() { date +%s%3N; }
end=$(( $(date +%s) + DUR ))

( while [ "$(date +%s)" -lt "$end" ]; do
    ts=$(now_ms)
    holder=$($K -n "$NS" get lease kubestasis.io -o jsonpath='{.spec.holderIdentity}' 2>/dev/null || echo "")
    pod=${holder%%_*}
    exists=no
    [ -n "$pod" ] && $K -n "$NS" get pod "$pod" >/dev/null 2>&1 && exists=yes
    read -r rep cur < <($K -n "$NS" get app "$APP" -o jsonpath='{.spec.replicas} {.status.currentReplicas}' 2>/dev/null || echo "? ?")
    pods=$($K -n "$NS" get pods -l "app.kubernetes.io/instance=$RELEASE" --no-headers 2>/dev/null | wc -l | tr -d ' ') || pods="?"
    echo "$ts,$pod,$exists,${rep:-?},${cur:-?},${pods:-?}" >> "$OUT/samples.csv"
    sleep 1
  done ) &
P1=$!

( while [ "$(date +%s)" -lt "$end" ]; do
    ts=$(now_ms)
    for p in $($K -n "$NS" get pods -l "app.kubernetes.io/instance=$RELEASE" \
        -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}' 2>/dev/null); do
      body=$($K get --raw "/api/v1/namespaces/$NS/pods/$p:8080/proxy/metrics" 2>/dev/null)
      total=$(printf '%s\n' "$body" | awk -v a="$APP" -v n="$NS" '
        /^kubestasis_scaling_decisions_total\{/ && index($0, "app=\"" a "\"") && index($0, "namespace=\"" n "\"") {s += $2}
        END {printf "%d", s+0}')
      up=$(printf '%s\n' "$body" | awk -v a="$APP" -v n="$NS" '
        /^kubestasis_scaling_decisions_total\{/ && index($0, "app=\"" a "\"") && index($0, "namespace=\"" n "\"") && index($0, "action=\"ScaleUp\"") {s += $2}
        END {printf "%d", s+0}')
      echo "$ts,$p,${total:-0},${up:-0}" >> "$OUT/metrics.csv"
    done
    sleep 5
  done ) &
P2=$!

( while [ "$(date +%s)" -lt "$end" ]; do
    ts=$(now_ms)
    $K get nodes -o jsonpath='{range .items[*]}{.metadata.name} {.status.conditions[?(@.type=="Ready")].status}{"\n"}{end}' 2>/dev/null |
      while read -r n r; do
        mp=$($K -n "$NS" get pods -l "app.kubernetes.io/instance=$RELEASE" \
            --field-selector "spec.nodeName=$n" --no-headers 2>/dev/null | awk '{print $1}' | paste -sd+ -)
        echo "$ts,$n,$r,${mp:-}" >> "$OUT/nodes.csv"
      done
    sleep 1
  done ) &
P3=$!

wait $P1 $P2 $P3
echo "ended_at=$(date -u +%FT%TZ)" >> "$OUT/meta.txt"

$K -n "$NS" get events --field-selector "involvedObject.name=$APP,involvedObject.kind=App" \
  --sort-by=.lastTimestamp -o custom-columns='TIME:.lastTimestamp,REASON:.reason,MSG:.message' \
  > "$OUT/events.txt" 2>&1
for p in $($K -n "$NS" get pods -l "app.kubernetes.io/instance=$RELEASE" \
    -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}' 2>/dev/null); do
  { echo "----- $p"; $K -n "$NS" logs "$p" --tail=200; } >> "$OUT/pods.txt" 2>&1
done
$K -n "$NS" get leases -o yaml > "$OUT/lease.txt" 2>&1
$K get nodes -o wide > "$OUT/final-nodes.txt" 2>&1
$K -n "$NS" get deploy,pods,app -o wide > "$OUT/final-workload.txt" 2>&1
echo "COLLECT_DONE $(date -u +%FT%TZ)"
