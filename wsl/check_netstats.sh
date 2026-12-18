#!/usr/bin/env bash
# 在 WSL2 的 Ubuntu 里运行：查看各实例里安卓网络统计相关的报错（第 4 版新增）。
# 用来判断待机崩溃（NetworkStats 报 FATAL EXCEPTION）是不是内核缺网络功能引起的。
# 用法：bash check_netstats.sh
# 看到大量 "Operation not permitted"、"TrafficController"、"BpfNetworkStats"、
# "PF_KEY" 之类的报错，说明很可能是内核缺功能，可以试 ANDROID_NET=1 重新编内核。
set -uo pipefail
PATTERN='TrafficController|BpfNetworkStats|NetworkStats|PF_KEY|bpfloader|netd.*(fail|error)|Operation not permitted'
for name in $(docker ps --format '{{.Names}}' | grep '^redroid-' | sort); do
  echo "===== $name ====="
  n=$(timeout 20 docker exec "$name" /system/bin/logcat -d 2>/dev/null | grep -Ec "$PATTERN")
  echo "相关日志行数：${n:-0}"
  timeout 20 docker exec "$name" /system/bin/logcat -d 2>/dev/null | grep -E "$PATTERN" | tail -n 15
  echo "BPF 文件系统里的统计表数量：$(timeout 8 docker exec "$name" sh -c 'ls /sys/fs/bpf 2>/dev/null | wc -l')"
  echo
done
echo "当前内核：$(uname -r)"
for o in NET_KEY XFRM_USER NETFILTER_XT_MATCH_BPF NETFILTER_XT_MATCH_OWNER NETFILTER_XT_MATCH_QUOTA; do
  v=$(zcat /proc/config.gz 2>/dev/null | grep -E "^CONFIG_$o=" | cut -d= -f2)
  echo "  CONFIG_$o=${v:-没有}"
done
