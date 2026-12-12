#!/usr/bin/env python3
"""三节点故障演练编排：从本地通过 SSH 注入故障，采集在 control-plane 上独立运行。

用法：python drill_run.py 1   /   python drill_run.py 2
注入与恢复时刻同时打印并追加到远端 artifacts/injections.txt。
"""
import datetime
import json
import os
import pathlib
import subprocess
import sys
import time

# 公网 IP 不在公开仓库里登记，按环境注入：
#   DRILL_CP       control-plane 公网 IP
#   DRILL_NODES    JSON 字典，键为节点 hostname，值为对应公网 IP
#   DRILL_SSH_KEY  SSH 私钥路径，默认 ~/.ssh/kubestasis_vllm_tencent
# 节点名与内网地址见 docs/drill/node-failure-drill.md §二。
KEY = os.environ.get("DRILL_SSH_KEY", str(pathlib.Path.home() / ".ssh" / "kubestasis_vllm_tencent"))
CP = os.environ["DRILL_CP"]
ART = "/home/ubuntu/drill/artifacts"
NODE_IP = json.loads(os.environ["DRILL_NODES"])
K = "kubectl --request-timeout=5s -n kubestasis-drill"


def ssh(ip, cmd, timeout=40):
    return subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-i", KEY, "ubuntu@" + ip, cmd],
        capture_output=True, text=True, timeout=timeout,
    )


def cp(cmd, timeout=40):
    return ssh(CP, cmd, timeout)


def utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg):
    line = utc() + " " + msg
    print(line, flush=True)
    cp("echo '" + line + "' >> " + ART + "/injections.txt")


def leader():
    cmd = ("K='" + K + "'; p=$($K get lease kubestasis.io -o jsonpath='{.spec.holderIdentity}'); "
           "p=${p%%_*}; n=$($K get pod \"$p\" -o jsonpath='{.spec.nodeName}' 2>/dev/null); echo \"$p $n\"")
    r = cp(cmd)
    parts = r.stdout.strip().split()
    if len(parts) != 2 or parts[1] not in NODE_IP:
        raise RuntimeError("拿不到 leader/节点: " + repr(r.stdout) + repr(r.stderr))
    return parts[0], parts[1]


def worker(node, cmd):
    ip = NODE_IP[node]
    r = ssh(ip, "sudo -n bash -c " + quote(cmd), timeout=60)
    out = (r.stdout + r.stderr).strip()
    if out:
        print("    [" + node + "] " + out.replace("\n", " | ")[:400], flush=True)
    if r.returncode != 0:
        print("    !! " + node + " 命令返回 " + str(r.returncode), flush=True)
    return r


def quote(s):
    return "'" + s.replace("'", "'\"'\"'") + "'"


def reset_app():
    cp(K + " patch app drill-app --type=merge -p '{\"spec\":{\"replicas\":1}}'")


def state():
    cmd = (K + " get app drill-app -o jsonpath='{.spec.replicas} {.status.currentReplicas} {.status.phase}'; echo; "
           "kubectl --request-timeout=5s get nodes --no-headers | awk '{print $1,$2}'; "
           "K='" + K + "'; echo lease=$($K get lease kubestasis.io -o jsonpath='{.spec.holderIdentity}' 2>/dev/null)")
    return cp(cmd).stdout.strip().replace("\n", " | ")


def stage1():
    time.sleep(10)
    log("STAGE1_START baseline")
    reset_app()
    log("BASELINE reset replicas=1")
    time.sleep(40)
    log("BASELINE_END " + state())

    # S1 节点级故障：停 kubelet 与 containerd
    p, n = leader()
    log("S1_INJECT node_failure leader=" + p + " node=" + n)
    reset_app()
    log("S1 reset replicas=1")
    worker(n, "systemctl stop kubelet; systemctl stop containerd")
    time.sleep(100)
    log("S1_OBSERVED " + state())
    worker(n, "systemctl start containerd; systemctl start kubelet")
    log("S1_RECOVER started containerd+kubelet")
    time.sleep(75)
    log("S1_SETTLED " + state())

    # S2 冻结 leader 进程（SIGSTOP / SIGCONT）
    p, n = leader()
    log("S2_INJECT sigstop leader=" + p + " node=" + n)
    reset_app()
    log("S2 reset replicas=1")
    worker(n, "kill -STOP $(pgrep -x kubestasis)")
    time.sleep(85)
    log("S2_OBSERVED " + state())
    worker(n, "kill -CONT $(pgrep -x kubestasis)")
    log("S2_RECOVER sent SIGCONT")
    time.sleep(75)
    log("S2_SETTLED " + state())
    log("STAGE1_END " + state())


def stage2():
    # S3 网络分区：切断 leader 所在 worker 到 apiserver
    p, n = leader()
    log("S3_INJECT partition leader=" + p + " node=" + n)
    reset_app()
    log("S3 reset replicas=1")
    worker(n, "iptables -I OUTPUT 1 -p tcp -d 10.96.0.1 --dport 443 -j DROP; "
              "iptables -I OUTPUT 1 -p tcp -d 172.19.0.7 --dport 6443 -j DROP; "
              "iptables -S OUTPUT | head -4")
    time.sleep(95)
    log("S3_OBSERVED " + state())
    worker(n, "iptables -D OUTPUT -p tcp -d 10.96.0.1 --dport 443 -j DROP; "
              "iptables -D OUTPUT -p tcp -d 172.19.0.7 --dport 6443 -j DROP; "
              "iptables -S OUTPUT | head -4")
    log("S3_RECOVER rules removed")
    time.sleep(85)
    log("S3_SETTLED " + state())
    time.sleep(35)
    log("STAGE2_END final " + state())


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "1"
    (stage1 if which == "1" else stage2)()
