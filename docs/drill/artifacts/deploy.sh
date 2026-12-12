#!/usr/bin/env bash
# 三节点故障演练：部署被测形态（照抄 hack/ha-verify.sh 第 1~3 步，参数按演练环境改）
set -euo pipefail

NS=kubestasis-drill
RELEASE=drill
APP=drill-app
IMG=ghcr.io/weirong-ui/kubestasis
TAG=b319dbce48544c61231b93316595af301910f670
PROM_QPS=105
TARGET_QPS=100

say() { printf '==> %s\n' "$*"; }

say "命名空间"
kubectl create ns "$NS" --dry-run=client -o yaml | kubectl apply -f - >/dev/null

say "假 Prometheus（固定 QPS=$PROM_QPS）"
cat > /tmp/fakeprom.conf <<EOF
server {
  listen 9090;
  location / {
    default_type application/json;
    return 200 '{"status":"success","data":{"resultType":"vector","result":[{"metric":{},"value":[1764000000,"$PROM_QPS"]}]}}';
  }
  location = /healthz { return 200 "ok"; }
}
EOF
kubectl -n "$NS" create configmap fakeprom --from-file=default.conf=/tmp/fakeprom.conf \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null
cat <<'EOF' | kubectl -n "$NS" apply -f - >/dev/null
apiVersion: apps/v1
kind: Deployment
metadata:
  name: fakeprom
spec:
  replicas: 1
  selector:
    matchLabels: {app: fakeprom}
  template:
    metadata:
      labels: {app: fakeprom}
    spec:
      containers:
        - name: fakeprom
          image: nginx:1.27-alpine
          ports: [{name: http, containerPort: 9090}]
          readinessProbe:
            httpGet: {path: /healthz, port: http}
            periodSeconds: 2
          volumeMounts:
            - {name: conf, mountPath: /etc/nginx/conf.d}
      volumes:
        - name: conf
          configMap: {name: fakeprom}
---
apiVersion: v1
kind: Service
metadata:
  name: fakeprom
spec:
  selector: {app: fakeprom}
  ports: [{name: http, port: 9090, targetPort: http}]
EOF
kubectl -n "$NS" rollout status deploy/fakeprom --timeout=180s >/dev/null

say "装 chart：replicaCount=2, leaderElection=true"
helm upgrade --install "$RELEASE" ~/drill/charts/kubestasis -n "$NS" \
  --set replicaCount=2 \
  --set leaderElection=true \
  --set image.repository="$IMG" \
  --set image.tag="$TAG" \
  --set image.pullPolicy=IfNotPresent \
  --set prometheus.url="http://fakeprom.$NS.svc:9090" \
  --set prometheus.window=1m \
  --set metrics.service.enabled=false >/dev/null
kubectl -n "$NS" rollout status "deploy/$RELEASE-kubestasis" --timeout=240s >/dev/null

say "被测 App（目标 QPS=$TARGET_QPS，期望副本恒为 2）"
kubectl -n "$NS" delete app "$APP" --ignore-not-found --wait=true --timeout=120s >/dev/null 2>&1 || true
cat <<EOF | kubectl apply -f - >/dev/null
apiVersion: kubestasis.io/v1alpha1
kind: App
metadata:
  name: $APP
  namespace: $NS
spec:
  image: kubestasis-demoapp:v1
  replicas: 1
  port: 8080
  readiness:
    type: HTTPGet
    path: /
  scaling:
    minReplicas: 1
    maxReplicas: 6
    cooldownSeconds: 0
    hysteresisPercent: 0
    scaleDownStabilizationSeconds: 0
    metrics:
      - type: QPS
        target: "$TARGET_QPS"
EOF
kubectl -n "$NS" wait --for=condition=Available "app/$APP" --timeout=180s >/dev/null

echo "=== DEPLOY_DONE $(date -u +%FT%TZ) ==="
kubectl -n "$NS" get deploy,pods -o wide
echo "--- lease ---"
kubectl -n "$NS" get lease kubestasis.io -o jsonpath='{.spec.holderIdentity}{"\n"}'
echo "--- app ---"
kubectl -n "$NS" get app "$APP" -o custom-columns='SPEC:.spec.replicas,CURRENT:.status.currentReplicas,PHASE:.status.phase,OBS:.status.observedGeneration,GEN:.metadata.generation'
