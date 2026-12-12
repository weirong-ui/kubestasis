#!/usr/bin/env python3
"""补充场景 S3b：把 D5 的网络分区做完整（FORWARD 链也要拦 Pod 流量）。

判定口径仍用采集前定稿的 D5，不改判定线；只在 S3 暴露注入手段边界后，
把规则下到 Pod 流量实际经过的链上，补一次可回放的轨迹。
"""
import time
import drill_run as d

d.ART = "/home/ubuntu/drill/artifacts-s3b"

time.sleep(12)
d.log("S3B_START " + d.state())
p, n = d.leader()
d.log("S3B_INJECT partition_full leader=" + p + " node=" + n + " ip=" + d.NODE_IP[n])
d.reset_app()
d.log("S3B reset replicas=1")
d.worker(n, "iptables -I OUTPUT 1 -p tcp -d 172.19.0.7 --dport 6443 -j DROP; "
           "iptables -I FORWARD 1 -p tcp -d 172.19.0.7 --dport 6443 -j DROP; "
           "echo OUTPUT; iptables -S OUTPUT | head -3; echo FORWARD; iptables -S FORWARD | head -3")
time.sleep(120)
d.log("S3B_OBSERVED " + d.state())
d.worker(n, "iptables -D OUTPUT -p tcp -d 172.19.0.7 --dport 6443 -j DROP; "
           "iptables -D FORWARD -p tcp -d 172.19.0.7 --dport 6443 -j DROP; "
           "echo restored; iptables -S FORWARD | head -3")
d.log("S3B_RECOVER rules removed")
time.sleep(100)
d.log("S3B_END final " + d.state())
