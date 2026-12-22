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

package decisionsink

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/go-logr/logr"
	"k8s.io/apimachinery/pkg/types"
)

type gatedWriter struct {
	bytes.Buffer
	entered chan struct{}
	resume  chan struct{}
	closed  bool
	fail    bool
}

func (w *gatedWriter) Write(p []byte) (int, error) {
	if w.entered != nil {
		w.entered <- struct{}{}
		<-w.resume
	}
	if w.fail {
		return 0, io.ErrShortWrite
	}
	return w.Buffer.Write(p)
}
func (w *gatedWriter) Close() error { w.closed = true; return nil }

func testRecord() *Record { return NewRecord(types.NamespacedName{Name: "sample", Namespace: "test"}) }

func TestQueueLossAndDrain(t *testing.T) {
	w := &gatedWriter{entered: make(chan struct{}), resume: make(chan struct{})}
	s := start(w, "test", "pod/one", "build", 1, logr.Discard())
	s.Submit(testRecord())
	<-w.entered
	submitted := make(chan struct{})
	go func() {
		s.Submit(testRecord())
		s.Submit(testRecord())
		close(submitted)
	}()
	select {
	case <-submitted:
	case <-time.After(3 * time.Second):
		t.Fatal("submit blocked behind writer")
	}
	w.resume <- struct{}{}
	<-w.entered
	s.Submit(testRecord())
	s.Submit(testRecord())
	w.resume <- struct{}{}
	<-w.entered
	close(w.resume)
	stats, err := s.Close()
	if err != nil || !w.closed || stats != (Stats{Submitted: 5, Written: 3, Dropped: 2, TrailingDrops: 1}) {
		t.Fatalf("close: %+v %v", stats, err)
	}
	dec := json.NewDecoder(&w.Buffer)
	for _, want := range []uint64{1, 2, 4} {
		var rec Record
		if err := dec.Decode(&rec); err != nil || rec.Seq != want || (rec.Dropped == 1) != (want == 4) {
			t.Fatalf("record: %+v %v", rec, err)
		}
	}
}

func TestWriteFailureIsTerminal(t *testing.T) {
	w := &gatedWriter{fail: true}
	s := start(w, "run", "pod/one", "build", 3, logr.Discard())
	for range 3 {
		s.Submit(testRecord())
	}
	stats, err := s.Close()
	if !errors.Is(err, io.ErrShortWrite) || !w.closed || stats != (Stats{Submitted: 3, Failed: 3}) {
		t.Fatalf("close: %+v %v", stats, err)
	}
}

func TestConcurrentCloseAndSubmit(t *testing.T) {
	w := &gatedWriter{}
	s := start(w, "run", "pod/one", "build", 8, logr.Discard())
	s.Submit(testRecord())
	var group sync.WaitGroup
	for range 20 {
		group.Add(1)
		go func() {
			defer group.Done()
			for range 50 {
				s.Submit(testRecord())
			}
		}()
	}
	stats, err := s.Close()
	group.Wait()
	again, err2 := s.Close()
	if stats != again || err != nil || err2 != nil || stats.Written < 1 || stats.Written+stats.Dropped != stats.Submitted {
		t.Fatalf("close: %+v %+v %v %v", stats, again, err, err2)
	}
}

func TestExclusiveFileAndInstance(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "trace")
	build := strings.Repeat("a", 40)
	log := logr.Discard()
	for _, cfg := range [][3]string{{"", "pod", build}, {"run", "", build}, {"run", "pod", "main"}} {
		if _, err := Open(path, cfg[0], cfg[1], cfg[2], 1, log); err == nil {
			t.Fatal("accepted invalid metadata")
		}
	}
	var prev string
	for _, name := range []string{path, path + "-2"} {
		s, err := Open(name, "run", "pod", build, 1, log)
		if err != nil {
			t.Fatal(err)
		}
		s.Submit(testRecord())
		if _, err = s.Close(); err != nil {
			t.Fatal(err)
		}
		if _, err = Open(name, "run", "pod", build, 1, log); !errors.Is(err, os.ErrExist) {
			t.Fatal("did not protect existing output")
		}
		b, err := os.ReadFile(name)
		if err != nil {
			t.Fatal(err)
		}
		var row Record
		if err = json.Unmarshal(b, &row); err != nil || !strings.HasPrefix(row.Instance, "pod/") || prev == row.Instance || row.Build != build || row.Run != "run" || row.Seq != 1 {
			t.Fatalf("bad identity: %s %v", b, err)
		}
		prev = row.Instance
		if info, err := os.Stat(name); err != nil || (runtime.GOOS != "windows" && info.Mode().Perm()&0077 != 0) {
			t.Fatal("output must be private")
		}
	}
}
