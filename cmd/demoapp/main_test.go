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

package main

import (
	"encoding/json"
	"errors"
	"net/url"
	"strings"
	"testing"
	"time"
)

// fakeTimeoutErr 实现 net.Error，模拟 http.Client 的 2s 超时经 *url.Error 包装后的样子。
type fakeTimeoutErr struct{}

func (fakeTimeoutErr) Error() string   { return "context deadline exceeded" }
func (fakeTimeoutErr) Timeout() bool   { return true }
func (fakeTimeoutErr) Temporary() bool { return false }

func urlErr(inner error) error {
	return &url.Error{Op: "Get", URL: "http://bench-ks.bench.svc:8080/", Err: inner}
}

func TestClassifyFailure(t *testing.T) {
	cases := []struct {
		name   string
		err    error
		status int
		want   string
	}{
		{"connection refused", urlErr(errors.New("dial tcp 10.0.0.7:8080: connect: connection refused")), 0, "connection_refused"},
		{"timeout via net.Error", urlErr(fakeTimeoutErr{}), 0, "timeout"},
		{"timeout via message", urlErr(errors.New("context deadline exceeded (Client.Timeout exceeded while awaiting headers)")), 0, "timeout"},
		{"unexpected EOF", urlErr(errors.New("unexpected EOF")), 0, "eof"},
		{"dns no such host", urlErr(errors.New("dial tcp: lookup bench-ks.bench.svc on 10.96.0.10:53: no such host")), 0, "dns"},
		{"dns lookup", urlErr(errors.New("dial tcp: lookup missing.svc: no such host")), 0, "dns"},
		{"network other", urlErr(errors.New("read: connection reset by peer")), 0, "network_other"},
		{"http 500", nil, 500, "http_5xx"},
		{"http 503", nil, 503, "http_5xx"},
		{"http 404", nil, 404, "http_4xx"},
		{"http 302", nil, 302, "http_other"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			got := classifyFailure(c.err, c.status)
			if got != c.want {
				t.Fatalf("classifyFailure(%v, %d) = %q, want %q", c.err, c.status, got, c.want)
			}
		})
	}
}

// 分类必须互斥且覆盖全部 8 类：脚本按 kind 分组计数，多出一个拼写就是一列空数据。
func TestClassifyFailureKnownKinds(t *testing.T) {
	known := map[string]bool{
		"connection_refused": true, "timeout": true, "eof": true, "dns": true,
		"network_other": true, "http_5xx": true, "http_4xx": true, "http_other": true,
	}
	inputs := []struct {
		err    error
		status int
	}{
		{urlErr(errors.New("connect: connection refused")), 0},
		{urlErr(fakeTimeoutErr{}), 0},
		{urlErr(errors.New("EOF")), 0},
		{urlErr(errors.New("lookup x: no such host")), 0},
		{urlErr(errors.New("boom")), 0},
		{nil, 500}, {nil, 404}, {nil, 302},
	}
	seen := map[string]bool{}
	for _, in := range inputs {
		kind := classifyFailure(in.err, in.status)
		if !known[kind] {
			t.Fatalf("未知类别 %q（脚本契约里没有这一列）", kind)
		}
		seen[kind] = true
	}
	if len(seen) != len(known) {
		t.Fatalf("只覆盖了 %d/%d 类，缺 %v", len(seen), len(known), missing(known, seen))
	}
}

func missing(known, seen map[string]bool) []string {
	out := []string{}
	for k := range known {
		if !seen[k] {
			out = append(out, k)
		}
	}
	return out
}

func TestFormatFailEvent(t *testing.T) {
	line := formatFailEvent("connection_refused", 0)
	if !strings.HasPrefix(string(line), failEventPrefix) {
		t.Fatalf("缺少前缀 %q: %s", failEventPrefix, line)
	}
	if !strings.HasSuffix(string(line), "\n") || strings.Count(string(line), "\n") != 1 {
		t.Fatalf("必须是单行: %q", line)
	}
	var e failEvent
	if err := json.Unmarshal(line[len(failEventPrefix):len(line)-1], &e); err != nil {
		t.Fatalf("事件行不是合法 JSON: %v (%s)", err, line)
	}
	if e.Kind != "connection_refused" || e.Status != 0 {
		t.Fatalf("字段不对: %+v", e)
	}
	ts, err := time.Parse(time.RFC3339Nano, e.TS)
	if err != nil {
		t.Fatalf("ts 不是 RFC3339Nano: %q, %v", e.TS, err)
	}
	if ts.Location() != time.UTC {
		t.Fatalf("ts 必须是 UTC（与 meta.started_at 同一基准），实际 %v", ts.Location())
	}
}

func TestFormatFailEventHTTPStatus(t *testing.T) {
	line := formatFailEvent("http_5xx", 503)
	var e failEvent
	if err := json.Unmarshal(line[len(failEventPrefix):len(line)-1], &e); err != nil {
		t.Fatal(err)
	}
	if e.Kind != "http_5xx" || e.Status != 503 {
		t.Fatalf("5xx 事件要带状态码: %+v", e)
	}
}
