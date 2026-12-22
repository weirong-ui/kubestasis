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
	"context"
	"testing"
	"time"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	a "github.com/weirong-ui/kubestasis/api/v1alpha1"
	"github.com/weirong-ui/kubestasis/internal/scaler"
)

type votes int

func (v *votes) DesiredReplicas(context.Context, *a.App, a.MetricTarget, int32) (int32, bool) {
	*v++
	return 5, *v == 1
}

func TestImmutableDecision(t *testing.T) {
	now := time.Date(2026, 12, 13, 12, 0, 0, 123456789, time.FixedZone("offset", 3600))
	at := metav1.NewTime(now.Add(-time.Nanosecond))
	app := &a.App{}
	app.Status.BelowTargetSince = &at
	app.Spec.Scaling = &a.ScalingPolicy{MinReplicas: 1, MaxReplicas: 10,
		Metrics: []a.MetricTarget{{Type: a.MetricQPS, Target: "10"}, {Type: a.MetricQPS, Target: "20"}}}
	var calls votes
	row := testRecord()
	engine := scaler.NewEngine().WithMetricsSource(&calls)
	d := engine.DecideObserved(context.Background(), app, func() time.Time { return now }, row)
	row.Decided(d)
	app.Spec.Scaling.Metrics[0].Target = "changed"
	at.Time = now
	d.Signals[a.MetricQPS] = 9
	if calls != 2 || !row.At.Equal(now) || row.At.Location() != time.UTC || row.At.Sub(*row.Input.Below) != time.Nanosecond ||
		row.Input.Current != 1 || row.Input.Metrics[0].Target != "10" || row.Decision.Signals[a.MetricQPS] != 5 ||
		len(row.Votes) != 2 || *row.Votes[0].Want != 5 || row.Votes[1].OK || row.Votes[1].Want != nil || row.Votes[1].Target != "20" {
		t.Fatalf("captured values changed: %+v", row)
	}
}
