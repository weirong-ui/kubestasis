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

package controller

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/go-logr/logr"
	corev1 "k8s.io/api/core/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	"k8s.io/apimachinery/pkg/runtime/schema"
	"sigs.k8s.io/controller-runtime/pkg/client"
	"sigs.k8s.io/controller-runtime/pkg/client/fake"
	"sigs.k8s.io/controller-runtime/pkg/client/interceptor"

	a "github.com/weirong-ui/kubestasis/api/v1alpha1"
	"github.com/weirong-ui/kubestasis/internal/decisionsink"
)

func TestDecisionSinkWriteConflict(t *testing.T) {
	for _, step := range []string{"spec", "prewrite"} {
		t.Run(step, func(t *testing.T) {
			app := newTestApp("sample", 2)
			app.Finalizers = []string{appFinalizer}
			app.UID = "identity"
			app.Spec.Env = []corev1.EnvVar{{Name: "APP_SETTING", Value: "private-value"}}
			app.Spec.Scaling = &a.ScalingPolicy{MinReplicas: 1, MaxReplicas: 10, Metrics: []a.MetricTarget{{Type: a.MetricQPS, Target: "20"}}}
			conflict := apierrors.NewConflict(schema.GroupResource{Resource: "apps"}, app.Name, errors.New("private-error"))
			var attempts int
			var version string
			hooks := interceptor.Funcs{
				SubResourcePatch: func(ctx context.Context, c client.Client, sub string, obj client.Object, p client.Patch, opts ...client.SubResourcePatchOption) error {
					if step == "prewrite" {
						return conflict
					}
					return c.SubResource(sub).Patch(ctx, obj, p, opts...)
				},
				Patch: func(ctx context.Context, c client.WithWatch, obj client.Object, p client.Patch, opts ...client.PatchOption) error {
					if _, ok := obj.(*a.App); !ok {
						return c.Patch(ctx, obj, p, opts...)
					}
					attempts++
					if attempts == 1 {
						return conflict
					}
					err := c.Patch(ctx, obj, p, opts...)
					version = obj.GetResourceVersion()
					return err
				},
			}
			c := fake.NewClientBuilder().WithScheme(testScheme(t)).WithStatusSubresource(&a.App{}).WithObjects(app).WithInterceptorFuncs(hooks).Build()
			r := newTestReconciler(c)
			r.Scaler.WithMetricsSource(fixedSource(6))
			path := filepath.Join(t.TempDir(), "trace")
			sink, err := decisionsink.Open(path, "run", "pod", strings.Repeat("b", 40), 2, logr.Discard())
			if err != nil {
				t.Fatal(err)
			}
			r.DecisionSink = sink
			res, err := r.Reconcile(context.Background(), reconcileReq(app.Name))
			stats, closeErr := sink.Close()
			if err != nil || closeErr != nil || stats.Written != 1 {
				t.Fatalf("reconcile: %v, sink: %+v %v", err, stats, closeErr)
			}
			data, err := os.ReadFile(path)
			if err != nil || bytes.Contains(data, []byte("private-")) || bytes.Contains(data, []byte(app.Spec.Image)) {
				t.Fatalf("invalid snapshot or private data: %v", err)
			}
			var row decisionsink.Record
			if err := json.Unmarshal(data, &row); err != nil {
				t.Fatal(err)
			}
			if row.ReturnedError || row.UID != app.UID || row.Input.Current != 2 || row.Input.Last != nil || row.Decision.To != 6 {
				t.Fatalf("unexpected input or decision: %s", data)
			}
			if step == "prewrite" {
				if !res.Requeue || attempts != 0 || row.Result["prewrite"] != "failed" || row.Result["spec"] != "not_attempted" || len(row.Versions) != 0 {
					t.Fatalf("lost conflict: %s", data)
				}
			} else if attempts != 2 || version == "" || row.Versions["spec"] != version || row.Result["spec"] != "ok" || row.Result["status"] != "ok" {
				t.Fatalf("lost successful retry: %s", data)
			}
		})
	}
}
