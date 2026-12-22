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

// Package decisionsink writes optional, per-process scaling snapshots for offline replay.
package decisionsink

import (
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"regexp"
	"sync"

	"github.com/go-logr/logr"
)

type Stats struct {
	Submitted, Dropped, Written, Failed uint64
	// TrailingDrops have no subsequent record to carry their count.
	TrailingDrops uint64
}

// Sink serializes completed reconciles in submission order. Only the worker
// touches the output. Once a write fails the stream may end mid-line, so stop
// appending, report the error immediately and count all remaining losses.
type Sink struct {
	run, instance, build        string
	queue                       chan *Record
	done                        chan struct{}
	mu                          sync.Mutex
	closed                      bool
	submitted, dropped, pending uint64

	// Single writer; read by Close only after done is closed.
	written, failed uint64
	err             error
}

var revision = regexp.MustCompile("^[0-9a-f]{40}$")

func Open(path, run, podUID, build string, capacity int, log logr.Logger) (*Sink, error) {
	if run == "" || podUID == "" || !revision.MatchString(build) || capacity < 1 {
		return nil, errors.New("decision capture requires a run, POD_UID, full build revision and positive capacity")
	}
	var id [16]byte
	if _, err := rand.Read(id[:]); err != nil {
		return nil, err
	}
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return nil, err
	}
	return start(f, run, fmt.Sprintf("%s/%x", podUID, id), build, capacity, log), nil
}

func start(w io.WriteCloser, run, instance, build string, capacity int, log logr.Logger) *Sink {
	s := &Sink{run: run, instance: instance, build: build, queue: make(chan *Record, capacity), done: make(chan struct{})}
	go func() {
		defer close(s.done)
		encoder := json.NewEncoder(w)
		for row := range s.queue {
			if s.err == nil {
				s.err = encoder.Encode(row)
				if s.err != nil {
					log.Error(s.err, "decision capture stopped writing", "seq", row.Seq)
				}
			}
			if s.err != nil {
				s.failed++
			} else {
				s.written++
			}
		}
		s.err = errors.Join(s.err, w.Close())
	}()
	return s
}

// Submit takes ownership of row. Never wait for disk or queue capacity.
// Assign seq before trying the send so a full queue leaves a visible gap.
func (s *Sink) Submit(row *Record) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return
	}
	s.submitted++
	row.Version, row.Build, row.Run, row.Instance = 1, s.build, s.run, s.instance
	row.Seq, row.Dropped = s.submitted, s.pending
	select {
	case s.queue <- row:
		s.pending = 0
	default:
		s.pending++
		s.dropped++
	}
}

// Close drains accepted rows and returns the same totals on repeated calls.
func (s *Sink) Close() (Stats, error) {
	s.mu.Lock()
	if !s.closed {
		s.closed = true
		close(s.queue)
	}
	s.mu.Unlock()
	<-s.done
	return Stats{Submitted: s.submitted, Dropped: s.dropped, TrailingDrops: s.pending,
		Written: s.written, Failed: s.failed}, s.err
}
