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
	"errors"
	"testing"
	"time"

	appsv1 "k8s.io/api/apps/v1"
	corev1 "k8s.io/api/core/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	"k8s.io/apimachinery/pkg/api/resource"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/apimachinery/pkg/types"
	clientgoscheme "k8s.io/client-go/kubernetes/scheme"
	ctrl "sigs.k8s.io/controller-runtime"
	"sigs.k8s.io/controller-runtime/pkg/client"
	"sigs.k8s.io/controller-runtime/pkg/client/fake"
	"sigs.k8s.io/controller-runtime/pkg/client/interceptor"

	appsv1alpha1 "github.com/weirong-ui/kubestasis/api/v1alpha1"
	"github.com/weirong-ui/kubestasis/internal/healer"
	"github.com/weirong-ui/kubestasis/internal/scaler"
)

func reconcileReq(name string) ctrl.Request {
	return ctrl.Request{NamespacedName: types.NamespacedName{Name: name, Namespace: "default"}}
}

func newTestReconciler(c client.Client) *AppReconciler {
	return &AppReconciler{
		Client:   c,
		Scheme:   c.Scheme(),
		Scaler:   scaler.NewEngine(),
		Healer:   healer.NewEngine(),
		Recorder: nil, // 单测无 recorder，emitEvent 应静默跳过而不是 panic
	}
}

func testScheme(t *testing.T) *runtime.Scheme {
	t.Helper()
	s := runtime.NewScheme()
	if err := clientgoscheme.AddToScheme(s); err != nil {
		t.Fatal(err)
	}
	if err := appsv1alpha1.AddToScheme(s); err != nil {
		t.Fatal(err)
	}
	return s
}

func int32Ptr(v int32) *int32 { return &v }

func newTestApp(name string, replicas int32) *appsv1alpha1.App {
	return &appsv1alpha1.App{
		ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: "default", Generation: 1},
		Spec: appsv1alpha1.AppSpec{
			Image:    "nginx:1.27-alpine",
			Replicas: int32Ptr(replicas),
			Port:     80,
		},
	}
}

// TestUpdateStatus_ReadsRealReplicas 锁住 P0 的核心修复：
// status.currentReplicas 必须取自 Deployment.status.readyReplicas，
// 而不是 spec.replicas —— 后者会让 kubectl get app 在 Pod 全挂时仍然显示"满编"。
func TestUpdateStatus_ReadsRealReplicas(t *testing.T) {
	ctx := context.Background()
	app := newTestApp("sample", 3)

	c := fake.NewClientBuilder().
		WithScheme(testScheme(t)).
		WithStatusSubresource(&appsv1alpha1.App{}).
		WithObjects(app).
		Build()

	deploy := &appsv1.Deployment{Status: appsv1.DeploymentStatus{
		ReadyReplicas:   2, // 只有 2 个就绪，spec 想要 3
		UpdatedReplicas: 2,
	}}

	r := newTestReconciler(c)
	if _, err := r.updateStatus(ctx, app, deploy, statusPatch{phase: appsv1alpha1.PhaseStable}); err != nil {
		t.Fatalf("updateStatus: %v", err)
	}

	var got appsv1alpha1.App
	if err := c.Get(ctx, types.NamespacedName{Name: "sample", Namespace: "default"}, &got); err != nil {
		t.Fatal(err)
	}

	if got.Status.CurrentReplicas != 2 {
		t.Errorf("currentReplicas = %d, want 2 (real ready), not spec value", got.Status.CurrentReplicas)
	}
	if got.Status.DesiredReplicas != 3 {
		t.Errorf("desiredReplicas = %d, want 3", got.Status.DesiredReplicas)
	}
	if got.Status.ObservedGeneration != 1 {
		t.Errorf("observedGeneration = %d, want 1", got.Status.ObservedGeneration)
	}
	if cond := findCondition(got.Status.Conditions, "Available"); cond == nil || cond.Status != metav1.ConditionFalse {
		t.Errorf("Available should be False when 2/3 ready, got %+v", cond)
	}
	if cond := findCondition(got.Status.Conditions, "Progressing"); cond == nil || cond.Status != metav1.ConditionTrue {
		t.Errorf("Progressing should be True when not all replicas updated, got %+v", cond)
	}
}

// TestUpdateStatus_AvailableWhenAllReady 完全就绪时 Available=True。
func TestUpdateStatus_AvailableWhenAllReady(t *testing.T) {
	ctx := context.Background()
	app := newTestApp("sample", 2)

	c := fake.NewClientBuilder().
		WithScheme(testScheme(t)).
		WithStatusSubresource(&appsv1alpha1.App{}).
		WithObjects(app).
		Build()

	deploy := &appsv1.Deployment{Status: appsv1.DeploymentStatus{
		ReadyReplicas:   2,
		UpdatedReplicas: 2,
	}}

	r := newTestReconciler(c)
	if _, err := r.updateStatus(ctx, app, deploy, statusPatch{phase: appsv1alpha1.PhaseStable}); err != nil {
		t.Fatal(err)
	}

	var got appsv1alpha1.App
	if err := c.Get(ctx, types.NamespacedName{Name: "sample", Namespace: "default"}, &got); err != nil {
		t.Fatal(err)
	}
	if cond := findCondition(got.Status.Conditions, "Available"); cond == nil || cond.Status != metav1.ConditionTrue {
		t.Errorf("Available should be True when 2/2 ready, got %+v", cond)
	}
	if cond := findCondition(got.Status.Conditions, "Progressing"); cond == nil || cond.Status != metav1.ConditionFalse {
		t.Errorf("Progressing should be False when all up to date, got %+v", cond)
	}
}

// TestUpdateStatus_NonScalingPathDoesNotRefreshLastScalingAt 锁住零值 bug。
// 修之前 canary / 自愈等提前返回分支传的 statusPatch 没带 decision，Action
// 是空串，而 ActionNone 是 "None"，比较成立，会在这些分支里意外刷新
// lastScalingAt、重置冷却起点。正常健康轮走 245 带真实 decision，不受影响；
// 本次压测没启用 canary、也没走自愈分支，所以这个 bug 不影响 43 轮采集数据。
func TestUpdateStatus_NonScalingPathDoesNotRefreshLastScalingAt(t *testing.T) {
	ctx := context.Background()
	app := newTestApp("sample", 2)
	t0 := metav1.NewTime(time.Now().Add(-2 * time.Minute).Truncate(time.Second))
	app.Status.LastScalingAt = &t0
	key := types.NamespacedName{Name: "sample", Namespace: "default"}

	c := fake.NewClientBuilder().
		WithScheme(testScheme(t)).
		WithStatusSubresource(&appsv1alpha1.App{}).
		WithObjects(app).
		Build()

	var before appsv1alpha1.App
	if err := c.Get(ctx, key, &before); err != nil {
		t.Fatal(err)
	}
	if before.Status.LastScalingAt == nil {
		t.Fatal("fake client 没保留初始 lastScalingAt，测试前提不成立")
	}

	deploy := &appsv1.Deployment{Status: appsv1.DeploymentStatus{
		ReadyReplicas:   2,
		UpdatedReplicas: 2,
	}}

	r := newTestReconciler(c)
	if _, err := r.updateStatus(ctx, app, deploy, statusPatch{phase: appsv1alpha1.PhaseStable}); err != nil {
		t.Fatal(err)
	}

	var got appsv1alpha1.App
	if err := c.Get(ctx, key, &got); err != nil {
		t.Fatal(err)
	}
	if got.Status.LastScalingAt == nil {
		t.Fatal("lastScalingAt 被非伸缩路径清空了")
	}
	if gotUTC, wantUTC := got.Status.LastScalingAt.UTC().Format(time.RFC3339), t0.UTC().Format(time.RFC3339); gotUTC != wantUTC {
		t.Errorf("lastScalingAt 被刷新：got %s, want %s（冷却起点不该被非伸缩路径改写）", gotUTC, wantUTC)
	}
}

// fixedSource 只回一个固定期望副本数，用来把 Reconcile 推到扩容路径。
type fixedSource int32

func (s fixedSource) DesiredReplicas(_ context.Context, _ *appsv1alpha1.App,
	_ appsv1alpha1.MetricTarget, _ int32) (int32, bool) {
	return int32(s), true
}

// TestReconcile_ScalingWritesLastScalingAtOnce 锁住双写消除：一轮伸缩里
// lastScalingAt 只由 pre-write 写一次；updateStatus 的 MergeFrom 基线已带该值，
// patch diff 不再带这个字段，两次读到的时间戳一致。
func TestReconcile_ScalingWritesLastScalingAtOnce(t *testing.T) {
	ctx := context.Background()
	app := newTestApp("sample", 1)
	app.Finalizers = []string{appFinalizer} // 跳过首次只加 finalizer 就返回的那一轮
	app.Spec.Scaling = &appsv1alpha1.ScalingPolicy{
		MinReplicas:     1,
		MaxReplicas:     10,
		CooldownSeconds: 120,
		Metrics:         []appsv1alpha1.MetricTarget{{Type: appsv1alpha1.MetricQPS, Target: "10"}},
	}
	key := types.NamespacedName{Name: "sample", Namespace: "default"}

	var writes int
	intercept := interceptor.Funcs{
		SubResourcePatch: func(ctx context.Context, c client.Client, sub string,
			obj client.Object, patch client.Patch, opts ...client.SubResourcePatchOption) error {
			if sub == "status" {
				if data, err := patch.Data(obj); err == nil && bytes.Contains(data, []byte("lastScalingAt")) {
					writes++
				}
			}
			return c.SubResource(sub).Patch(ctx, obj, patch, opts...)
		},
	}

	c := fake.NewClientBuilder().
		WithScheme(testScheme(t)).
		WithStatusSubresource(&appsv1alpha1.App{}).
		WithObjects(app).
		WithInterceptorFuncs(intercept).
		Build()

	r := newTestReconciler(c)
	r.Scaler = scaler.NewEngine().WithMetricsSource(fixedSource(5))
	if _, err := r.Reconcile(ctx, reconcileReq("sample")); err != nil {
		t.Fatalf("reconcile: %v", err)
	}

	var got appsv1alpha1.App
	if err := c.Get(ctx, key, &got); err != nil {
		t.Fatal(err)
	}
	if got.Status.LastScalingAt == nil {
		t.Fatal("伸缩路径没有写入 lastScalingAt")
	}
	if writes != 1 {
		t.Errorf("lastScalingAt 被写了 %d 次，want 1（pre-write 一次，updateStatus 不该再带）", writes)
	}
	if got.Spec.Replicas == nil || *got.Spec.Replicas != 5 {
		t.Errorf("扩容未落地：spec.replicas = %v, want 5", got.Spec.Replicas)
	}
}

func TestReconcile_HealthOmittedDoesNotHeal(t *testing.T) {
	ctx := context.Background()
	app := newTestApp("sample", 2)
	app.Finalizers = []string{appFinalizer}
	key := types.NamespacedName{Name: "sample", Namespace: "default"}
	bad := &corev1.Pod{
		ObjectMeta: metav1.ObjectMeta{
			Name: "bad-1", Namespace: "default",
			Labels: map[string]string{labelManagedBy: "kubestasis", labelApp: "sample"},
		},
		Status: corev1.PodStatus{
			Phase: corev1.PodRunning,
			ContainerStatuses: []corev1.ContainerStatus{{
				Name: "sample",
				State: corev1.ContainerState{Waiting: &corev1.ContainerStateWaiting{
					Reason: "CrashLoopBackOff",
				}},
			}},
		},
	}
	c := fake.NewClientBuilder().WithScheme(testScheme(t)).
		WithStatusSubresource(&appsv1alpha1.App{}).WithObjects(app, bad).Build()
	r := newTestReconciler(c)
	if _, err := r.Reconcile(ctx, reconcileReq("sample")); err != nil {
		t.Fatalf("reconcile: %v", err)
	}

	var got appsv1alpha1.App
	if err := c.Get(ctx, key, &got); err != nil {
		t.Fatal(err)
	}
	if got.Status.Phase != appsv1alpha1.PhaseStable {
		t.Fatalf("health omitted must not enter healing phase, got %s", got.Status.Phase)
	}
	if got.Spec.Replicas == nil || *got.Spec.Replicas != 2 {
		t.Fatalf("health omitted must not change replicas, got %v", got.Spec.Replicas)
	}
	if err := c.Get(ctx, types.NamespacedName{Name: "bad-1", Namespace: "default"}, &corev1.Pod{}); err != nil {
		t.Fatalf("health omitted must not evict the bad pod: %v", err)
	}
}

// Inspect 读 Pod 失败时 Reconcile 必须返回 error，让 controller-runtime 退避重试。
// 没有 RequeueAfter 也没有 Pod watch，静默跳过一轮就等于把自愈丢了。
func TestReconcile_InspectListFailureRequeues(t *testing.T) {
	ctx := context.Background()
	app := newTestApp("sample", 2)
	app.Finalizers = []string{appFinalizer}
	key := types.NamespacedName{Name: "sample", Namespace: "default"}

	intercept := interceptor.Funcs{
		List: func(ctx context.Context, c client.WithWatch, list client.ObjectList, opts ...client.ListOption) error {
			if _, ok := list.(*corev1.PodList); ok {
				return errors.New("apiserver unavailable")
			}
			return c.List(ctx, list, opts...)
		},
	}
	c := fake.NewClientBuilder().
		WithScheme(testScheme(t)).
		WithStatusSubresource(&appsv1alpha1.App{}).
		WithObjects(app).
		WithInterceptorFuncs(intercept).
		Build()

	r := newTestReconciler(c)
	if _, err := r.Reconcile(ctx, reconcileReq("sample")); err == nil {
		t.Fatal("inspect list failure must make Reconcile return an error so controller-runtime backs off")
	}
	var got appsv1alpha1.App
	if err := c.Get(ctx, key, &got); err != nil {
		t.Fatal(err)
	}
	if got.Status.Phase == appsv1alpha1.PhaseHealing {
		t.Fatal("read failure must not fabricate a healing phase")
	}
	if got.Spec.Replicas == nil || *got.Spec.Replicas != 2 {
		t.Fatalf("read failure must not change replicas, got %v", got.Spec.Replicas)
	}
}

// TestEnsureDeployment_SetsOwnerAndLabels 验证生成的 Deployment：
// ownerReference（级联删除 + Owns() 触发）与托管标签（README 的 -l 查询）。
func TestEnsureDeployment_SetsOwnerAndLabels(t *testing.T) {
	ctx := context.Background()
	app := newTestApp("sample", 2)

	c := fake.NewClientBuilder().
		WithScheme(testScheme(t)).
		WithObjects(app).
		Build()

	r := newTestReconciler(c)
	deploy, err := r.ensureDeployment(ctx, app)
	if err != nil {
		t.Fatalf("ensureDeployment: %v", err)
	}

	if len(deploy.OwnerReferences) != 1 || deploy.OwnerReferences[0].Kind != "App" {
		t.Errorf("ownerReference not set: %+v", deploy.OwnerReferences)
	}
	if deploy.Labels[labelManagedBy] != "kubestasis" {
		t.Errorf("deployment missing managed-by label: %v", deploy.Labels)
	}
	if deploy.Spec.Template.Labels[labelManagedBy] != "kubestasis" {
		t.Errorf("pod template missing managed-by label: %v", deploy.Spec.Template.Labels)
	}
	if *deploy.Spec.Replicas != 2 {
		t.Errorf("replicas = %d, want 2", *deploy.Spec.Replicas)
	}
}

// TestEnsureService_SelectorMatchesPodTemplate Service 不通的头号原因：
// svc.spec.selector 必须和 deployment 的 pod template labels 完全一致。
func TestEnsureService_SelectorMatchesPodTemplate(t *testing.T) {
	ctx := context.Background()
	app := newTestApp("sample", 2)

	c := fake.NewClientBuilder().
		WithScheme(testScheme(t)).
		WithObjects(app).
		Build()

	r := newTestReconciler(c)
	deploy, err := r.ensureDeployment(ctx, app)
	if err != nil {
		t.Fatal(err)
	}
	svc, err := r.ensureService(ctx, app)
	if err != nil {
		t.Fatal(err)
	}

	for k, v := range svc.Spec.Selector {
		if deploy.Spec.Template.Labels[k] != v {
			t.Errorf("selector %s=%s not in pod labels %v", k, v, deploy.Spec.Template.Labels)
		}
	}
	if svc.Spec.Type != corev1.ServiceTypeClusterIP {
		t.Errorf("service type = %s, want ClusterIP", svc.Spec.Type)
	}
	if svc.Spec.Ports[0].Port != 80 || svc.Spec.Ports[0].TargetPort.IntVal != 80 {
		t.Errorf("port mapping wrong: %+v", svc.Spec.Ports)
	}
}

// TestReconcile_FinalizerAddedAndRemoved Finalizer 时序：先加后摘，且删除时放行。
func TestReconcile_FinalizerLifecycle(t *testing.T) {
	ctx := context.Background()

	newClient := func(t *testing.T, app *appsv1alpha1.App) client.Client {
		return fake.NewClientBuilder().
			WithScheme(testScheme(t)).
			WithStatusSubresource(&appsv1alpha1.App{}).
			WithObjects(app).
			Build()
	}

	t.Run("首次 Reconcile 加上 finalizer", func(t *testing.T) {
		c := newClient(t, newTestApp("sample", 1))
		r := newTestReconciler(c)
		if _, err := r.Reconcile(ctx, reconcileReq("sample")); err != nil {
			t.Fatalf("reconcile: %v", err)
		}
		var got appsv1alpha1.App
		if err := c.Get(ctx, types.NamespacedName{Name: "sample", Namespace: "default"}, &got); err != nil {
			t.Fatal(err)
		}
		if !containsFinalizer(&got) {
			t.Fatal("finalizer should be added on first reconcile")
		}
	})

	t.Run("带 deletionTimestamp 的对象被放行（finalizer 摘除后对象真正删除）", func(t *testing.T) {
		app := newTestApp("dying", 1)
		now := metav1.Now()
		app.DeletionTimestamp = &now
		app.Finalizers = []string{appFinalizer}

		c := newClient(t, app)
		r := newTestReconciler(c)
		if _, err := r.Reconcile(ctx, reconcileReq("dying")); err != nil {
			t.Fatalf("reconcile: %v", err)
		}
		// finalizer 摘除后对象应被真正删除（fake client 会模拟完整的删除语义）
		var got appsv1alpha1.App
		err := c.Get(ctx, types.NamespacedName{Name: "dying", Namespace: "default"}, &got)
		if !apierrors.IsNotFound(err) {
			t.Fatalf("object should be gone after finalizer removal, got err=%v", err)
		}
	})
}

func TestAppPortFallback(t *testing.T) {
	// 旧对象的 port 可能为 0（CRD default 只对新对象生效），直接建 Service 会被拒
	app := newTestApp("old", 1)
	app.Spec.Port = 0
	if got := appPort(app); got != 8080 {
		t.Errorf("appPort fallback = %d, want 8080", got)
	}
}

func TestDesiredReplicas(t *testing.T) {
	app := newTestApp("sample", 4)
	if got := desiredReplicas(app); got != 4 {
		t.Errorf("desiredReplicas = %d, want 4", got)
	}
	noReplicas := newTestApp("sample", 0)
	noReplicas.Spec.Replicas = nil
	if got := desiredReplicas(noReplicas); got != 1 {
		t.Errorf("desiredReplicas default = %d, want 1", got)
	}
}

func findCondition(conds []metav1.Condition, typ string) *metav1.Condition {
	for i := range conds {
		if conds[i].Type == typ {
			return &conds[i]
		}
	}
	return nil
}

func containsFinalizer(app *appsv1alpha1.App) bool {
	for _, f := range app.Finalizers {
		if f == appFinalizer {
			return true
		}
	}
	return false
}

// TestEnsureDeployment_ResourcesPassthrough spec.resources 必须原样落到托管
// Deployment；省略时不能凭空塞默认值（资源预算由使用者决定，控制器不猜）。
func TestEnsureDeployment_ResourcesPassthrough(t *testing.T) {
	ctx := context.Background()
	app := newTestApp("sample", 2)

	// ① 省略：Pod 保持 BestEffort（Resources 零值）
	c := fake.NewClientBuilder().WithScheme(testScheme(t)).WithObjects(app).Build()
	deploy, err := newTestReconciler(c).ensureDeployment(ctx, app)
	if err != nil {
		t.Fatal(err)
	}
	got := deploy.Spec.Template.Spec.Containers[0].Resources
	if len(got.Requests) != 0 || len(got.Limits) != 0 {
		t.Fatalf("resources must stay empty when omitted, got %+v", got)
	}

	// ② 声明：requests/limits 逐项对齐
	app.Spec.Resources = &corev1.ResourceRequirements{
		Requests: corev1.ResourceList{
			corev1.ResourceCPU:    resource.MustParse("250m"),
			corev1.ResourceMemory: resource.MustParse("64Mi"),
		},
		Limits: corev1.ResourceList{
			corev1.ResourceCPU:    resource.MustParse("500m"),
			corev1.ResourceMemory: resource.MustParse("128Mi"),
		},
	}
	deploy2, err := newTestReconciler(c).ensureDeployment(ctx, app)
	if err != nil {
		t.Fatal(err)
	}
	got = deploy2.Spec.Template.Spec.Containers[0].Resources
	if got.Requests.Cpu().String() != "250m" || got.Limits.Cpu().String() != "500m" {
		t.Fatalf("cpu resources not passed through: req=%v lim=%v", got.Requests.Cpu(), got.Limits.Cpu())
	}
	if got.Limits.Memory().String() != "128Mi" {
		t.Fatalf("memory limit not passed through: %v", got.Limits.Memory())
	}
	// 不能共享指针：改 Deployment 不能反向污染 App 对象
	deploy2.Spec.Template.Spec.Containers[0].Resources.Requests[corev1.ResourceCPU] = resource.MustParse("1")
	if app.Spec.Resources.Requests.Cpu().String() != "250m" {
		t.Fatal("resources must be deep-copied, App mutated through deployment pointer")
	}
}

// TestEnsureDeployment_EnvPassthrough 用户 env 原样透传，且 APP_NAME/
// POD_NAMESPACE 由控制器强制注入、不被用户的同名声明覆盖。
func TestEnsureDeployment_EnvPassthrough(t *testing.T) {
	ctx := context.Background()
	app := newTestApp("sample", 1)
	app.Spec.Env = []corev1.EnvVar{
		{Name: "CPU_SPIN_MS", Value: "8"},
		// 恶意/误配：即便绕过 Webhook 也必须在控制器层被过滤
		{Name: "APP_NAME", Value: "hijacked"},
	}
	c := fake.NewClientBuilder().WithScheme(testScheme(t)).WithObjects(app).Build()
	deploy, err := newTestReconciler(c).ensureDeployment(ctx, app)
	if err != nil {
		t.Fatal(err)
	}
	env := deploy.Spec.Template.Spec.Containers[0].Env

	var spin, appName string
	appNameCount := 0
	for _, e := range env {
		switch e.Name {
		case "CPU_SPIN_MS":
			spin = e.Value
		case "APP_NAME":
			appName = e.Value
			appNameCount++
		}
	}
	if spin != "8" {
		t.Errorf("user env not passed through: %+v", env)
	}
	if appName != "sample" || appNameCount != 1 {
		t.Errorf("APP_NAME must be injected exactly once as %q, got %q x%d", "sample", appName, appNameCount)
	}
}
