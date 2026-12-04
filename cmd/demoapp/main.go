/*
Copyright 2026 weirong-ui

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
*/

// demoapp 是 KubeStasis 的演示负载：一个暴露 Prometheus 指标的最小 HTTP 服务。
//
// 设计取舍：
//   - 不引 client_golang：/metrics 就是几行文本，手写文本格式零依赖，
//     镜像里少一层 supply chain
//   - 指标标签 app=/namespace= 来自 KubeStasis 注入的 APP_NAME/POD_NAMESPACE
//     环境变量，与 internal/scaler/prometheus.go 的 PromQL 模板约定一致
//   - -crash 模式用于构建 crashloop 镜像，验证自愈引擎
//   - -loadgen 模式把同一个二进制变成负载发生器，demo 少维护一个镜像
//   - 2026-12-04 起 -loadgen 额外输出逐条失败事件（LOADGEN_FAIL JSON 行），
//     供 docs/benchmark/failure-telemetry.md 描述的数据契约使用。旧的
//     "loadgen stats: ok=.. fail=.." 行原样保留，D2a 的轮末抓取逻辑不变。
package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"math/rand"
	"net"
	"net/http"
	"os"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

var (
	requestsOK  atomic.Int64
	requests5xx atomic.Int64
)

// failEventPrefix 是 kubectl logs 里筛事件行的固定前缀，脚本侧 grep 它。
const failEventPrefix = "LOADGEN_FAIL "

// failEvent 刻意只留三个字段。突发档 150 QPS 若全失败，一轮约 7.2 万条事件，
// 按每行 ~70B 算约 5MB，低于 kubelet 默认 10Mi 的日志轮转阈值；把 detail、
// target URL 塞进来会翻几倍，反而可能把事件流头部裁掉（见 failure-telemetry.md）。
type failEvent struct {
	TS     string `json:"ts"`     // RFC3339Nano UTC，与 meta 的 started_at 同一时间基准
	Kind   string `json:"kind"`   // classifyFailure 的互斥类别
	Status int    `json:"status"` // HTTP 状态码；网络错误为 0
}

var failMu sync.Mutex // 多 goroutine 写 stdout，一次 Write 一行，避免行交错

func main() {
	listen := flag.String("listen", ":8080", "HTTP listen address")
	crash := flag.Bool("crash", false, "exit immediately (builds a crashloop image)")
	loadgen := flag.String("loadgen", "", "load generator mode: target base URL")
	qps := flag.Int("qps", 100, "loadgen requests per second")
	flag.Parse()

	if *crash {
		fmt.Fprintln(os.Stderr, "demoapp: -crash specified, exiting (simulating a broken release)")
		os.Exit(1)
	}
	if *loadgen != "" {
		runLoadgen(*loadgen, *qps)
		return
	}

	appName := os.Getenv("APP_NAME")
	if appName == "" {
		appName = "unknown"
	}
	namespace := os.Getenv("POD_NAMESPACE")
	if namespace == "" {
		namespace = "default"
	}

	// ERROR_RATE=0.3 表示 30% 的请求返回 500，用于金丝雀回滚演示
	errorRate := 0.0
	if v := os.Getenv("ERROR_RATE"); v != "" {
		fmt.Sscanf(v, "%f", &errorRate)
	}

	// CPU_SPIN_MS=N 表示每个请求忙等 N 毫秒，让 CPU 消耗与 QPS 成正比。
	// 压测对比（vs 原生 CPU 型 HPA）需要它：没有真实 CPU 负载，HPA 永远不动。
	cpuSpinMs := 0
	if v := os.Getenv("CPU_SPIN_MS"); v != "" {
		fmt.Sscanf(v, "%d", &cpuSpinMs)
	}

	mux := http.NewServeMux()
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if errorRate > 0 && rand.Float64() < errorRate {
			requests5xx.Add(1)
			http.Error(w, "injected failure", http.StatusInternalServerError)
			return
		}
		if cpuSpinMs > 0 {
			busySpin(time.Duration(cpuSpinMs) * time.Millisecond)
		}
		requestsOK.Add(1)
		fmt.Fprintf(w, "ok from %s/%s\n", namespace, appName)
	})
	mux.HandleFunc("/healthz", func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	})
	mux.HandleFunc("/metrics", func(w http.ResponseWriter, _ *http.Request) {
		// Prometheus 文本格式。标签维度与 scaler 默认 PromQL 对齐：
		//   sum(rate(http_requests_total{app="...",namespace="..."}[5m]))
		//   sum(rate(http_requests_total{...,status=~"5.."}[5m]))
		w.Header().Set("Content-Type", "text/plain; version=0.0.4")
		fmt.Fprintf(w, "# HELP http_requests_total Total HTTP requests.\n# TYPE http_requests_total counter\n")
		fmt.Fprintf(w, "http_requests_total{app=%q,namespace=%q,status=\"200\"} %d\n",
			appName, namespace, requestsOK.Load())
		fmt.Fprintf(w, "http_requests_total{app=%q,namespace=%q,status=\"500\"} %d\n",
			appName, namespace, requests5xx.Load())
	})

	fmt.Printf("demoapp listening on %s (app=%s namespace=%s errorRate=%.2f cpuSpinMs=%d)\n",
		*listen, appName, namespace, errorRate, cpuSpinMs)
	if err := http.ListenAndServe(*listen, mux); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

// busySpin 让当前 goroutine 忙等 d。编译器不会优化掉它：结果写进全局计数器。
var spinSink atomic.Int64

func busySpin(d time.Duration) {
	deadline := time.Now().Add(d)
	n := int64(0)
	for time.Now().Before(deadline) {
		n++
	}
	spinSink.Add(n)
}

// classifyFailure 把一次失败归入互斥类别。err != nil 时 status 必须为 0。
// 顺序有讲究：先认 net.Error 的 Timeout()，再认字符串——*url.Error 自己实现了
// net.Error，但只有底层错误真超时时 Timeout() 才为 true。
func classifyFailure(err error, status int) string {
	if err != nil {
		var ne net.Error
		if errors.As(err, &ne) && ne.Timeout() {
			return "timeout"
		}
		s := err.Error()
		switch {
		case strings.Contains(s, "connection refused"):
			return "connection_refused"
		case strings.Contains(s, "EOF"):
			return "eof"
		case strings.Contains(s, "no such host"), strings.Contains(s, "lookup "):
			return "dns"
		case strings.Contains(s, "deadline exceeded"), strings.Contains(s, "timeout"):
			return "timeout"
		default:
			return "network_other"
		}
	}
	switch {
	case status >= 500:
		return "http_5xx"
	case status >= 400:
		return "http_4xx"
	default:
		return "http_other"
	}
}

// formatFailEvent 把事件编码成单行；独立成函数是为了能单测而不必捕获 stdout。
func formatFailEvent(kind string, status int) []byte {
	b, err := json.Marshal(failEvent{
		TS:     time.Now().UTC().Format(time.RFC3339Nano),
		Kind:   kind,
		Status: status,
	})
	if err != nil {
		return nil
	}
	line := make([]byte, 0, len(failEventPrefix)+len(b)+1)
	line = append(line, failEventPrefix...)
	line = append(line, b...)
	return append(line, '\n')
}

func emitFailEvent(kind string, status int) {
	line := formatFailEvent(kind, status)
	if line == nil {
		return
	}
	failMu.Lock()
	defer failMu.Unlock()
	_, _ = os.Stdout.Write(line)
}

// runLoadgen 以固定 QPS 打目标地址。token bucket 简化版：按 tick 发放配额。
func runLoadgen(target string, qps int) {
	if qps <= 0 {
		qps = 1
	}
	// 逐条事件默认开；LOADGEN_FAIL_EVENTS=0 可关（留给不想放大日志的场景）。
	// 压测清单的 args 不变，新镜像 v2-telemetry 显式启用本能力。
	failEvents := os.Getenv("LOADGEN_FAIL_EVENTS") != "0"
	fmt.Printf("loadgen: %d qps -> %s\n", qps, target)
	fmt.Printf("loadgen fail events: %v\n", failEvents)
	client := &http.Client{Timeout: 2 * time.Second}
	interval := time.Second / time.Duration(qps)
	var ok, fail atomic.Int64
	go func() { // 每 10s 打一次统计，demo 录屏时肉眼可见；D2a 的 meta 抓这一行
		for range time.Tick(10 * time.Second) {
			fmt.Printf("loadgen stats: ok=%d fail=%d\n", ok.Load(), fail.Load())
		}
	}()
	for range time.Tick(interval) {
		go func() {
			resp, err := client.Get(target + "/")
			if err != nil {
				fail.Add(1)
				if failEvents {
					emitFailEvent(classifyFailure(err, 0), 0)
				}
				return
			}
			resp.Body.Close()
			if resp.StatusCode < 500 {
				ok.Add(1)
			} else {
				fail.Add(1)
				if failEvents {
					emitFailEvent(classifyFailure(nil, resp.StatusCode), resp.StatusCode)
				}
			}
		}()
	}
}
