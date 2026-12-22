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
	"maps"
	"time"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/types"

	a "github.com/weirong-ui/kubestasis/api/v1alpha1"
	"github.com/weirong-ui/kubestasis/internal/scaler"
)

// Record is an allowlist. In particular, never serialize the App, environment,
// events, error strings or free-form decision descriptions.
type Record struct {
	Version         int               `json:"v"`
	Build           string            `json:"build"`
	Run             string            `json:"run"`
	Instance        string            `json:"instance"`
	Seq             uint64            `json:"seq"`
	Dropped         uint64            `json:"dropped"`
	At              time.Time         `json:"at"`
	FinishedAt      time.Time         `json:"finished_at"`
	Namespace       string            `json:"namespace"`
	Name            string            `json:"name"`
	UID             types.UID         `json:"uid,omitempty"`
	ResourceVersion string            `json:"resource_version,omitempty"`
	Path            string            `json:"path"`
	ReturnedError   bool              `json:"returned_error"`
	Evaluated       bool              `json:"evaluated"`
	Input           *Input            `json:"input,omitempty"`
	Votes           []Vote            `json:"votes"`
	Decision        *Decision         `json:"decision,omitempty"`
	Result          map[string]string `json:"result"`
	Versions        map[string]string `json:"write_versions"`
}

type Input struct {
	Current   int32      `json:"current"`
	HasPolicy bool       `json:"has_policy"`
	HasSource bool       `json:"has_source"`
	Below     *time.Time `json:"below_target_since"`
	Last      *time.Time `json:"last_scaling_at"`
	*Policy
}

type Policy struct {
	Min        int32            `json:"min"`
	Max        int32            `json:"max"`
	Window     int              `json:"window_s"`
	Cooldown   int              `json:"cooldown_s"`
	Step       int              `json:"step_pct"`
	Hysteresis int              `json:"hysteresis_pct"`
	Metrics    []a.MetricTarget `json:"metrics"`
}

type Vote struct {
	Index int `json:"index"`
	a.MetricTarget
	OK   bool   `json:"ok"`
	Want *int32 `json:"want"`
}

type Decision struct {
	Action  scaler.Action          `json:"action"`
	To      int32                  `json:"to"`
	Reason  string                 `json:"reason_code"`
	Timer   string                 `json:"timer_op"`
	Signals map[a.MetricType]int32 `json:"signals"`
}

func NewRecord(key types.NamespacedName) *Record {
	return &Record{
		At: time.Now().UTC(), Namespace: key.Namespace, Name: key.Name, Path: "get",
		Votes: []Vote{}, Versions: map[string]string{},
		Result: map[string]string{"timer": "not_attempted", "prewrite": "not_attempted", "spec": "not_attempted", "status": "not_attempted"},
	}
}

func (r *Record) Enter(path string) {
	if r != nil {
		r.Path = path
	}
}

func utc(t *metav1.Time) *time.Time {
	if t == nil {
		return nil
	}
	instant := t.UTC()
	return &instant
}

// Start records the exact Decide clock before the first metrics call. For
// skipped rounds At remains the time Reconcile started.
func (r *Record) Start(now time.Time, app *a.App, current int32, source bool) {
	p := app.Spec.Scaling
	r.At = now.UTC()
	r.Input = &Input{Current: current, HasPolicy: p != nil, HasSource: source,
		Below: utc(app.Status.BelowTargetSince), Last: utc(app.Status.LastScalingAt)}
	if p != nil {
		r.Input.Policy = &Policy{Min: p.MinReplicas, Max: p.MaxReplicas, Window: p.StabilizationSeconds(),
			Cooldown: p.CooldownSeconds, Step: p.ScaleDownStep(), Hysteresis: p.Hysteresis(),
			Metrics: append([]a.MetricTarget{}, p.Metrics...)}
	}
}

func (r *Record) Vote(target a.MetricTarget, want int32, ok bool) {
	v := Vote{Index: len(r.Votes), MetricTarget: target, OK: ok}
	if ok {
		v.Want = &want
	}
	r.Votes = append(r.Votes, v)
}

func (r *Record) Decided(d scaler.Decision) {
	r.Path, r.Evaluated = "scaler", true
	op := "keep"
	if d.BelowTarget.Set {
		op = "clear"
		if d.BelowTarget.Value != nil {
			op = "set"
		}
	}
	r.Decision = &Decision{Action: d.Action, To: d.ToReplicas, Reason: d.ReasonCode,
		Timer: op, Signals: maps.Clone(d.Signals)}
}

// Write records the final step outcome before conflict handling can turn
// the reconcile error into a requeue. Only successful replies carry versions.
func (r *Record) Write(step, version string, err error) {
	if r == nil {
		return
	}
	if err != nil {
		r.Result[step] = "failed"
		return
	}
	r.Result[step] = "ok"
	if version != "" {
		r.Versions[step] = version
	}
}
