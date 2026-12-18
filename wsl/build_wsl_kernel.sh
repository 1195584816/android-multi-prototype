#!/usr/bin/env bash
# 在 WSL2 的 Ubuntu 里运行：编译一个带 binder 支持的 WSL2 内核，供 Redroid 使用。
# 用法：bash build_wsl_kernel.sh [内核标签]
#      ANDROID_NET=1 bash build_wsl_kernel.sh   （第 4 版新增，试验用：再把安卓网络统计
#      和 netd 常用的一组网络功能编进内核，针对实例待机时 NetworkStats 崩溃。原因还没确认，
#      所以默认不开。）
#   不带参数时，自动使用你当前 WSL 内核的同版本（uname -r）。
#   例：bash build_wsl_kernel.sh linux-msft-wsl-6.6.87.2
# 产物：~/wsl-kernel/bzImage-redroid，并复制到 C:\wsl-kernel\bzImage-redroid.new
#   WSL 运行时不能覆盖正在使用的内核，所以先放成 .new，
#   再在 Windows 上运行 windows\install_kernel.bat（会先 wsl --shutdown 再替换）。
# 只改最少的选项：binder、dma_heap、Docker 需要的网桥和防火墙（必须编进内核 =y，
# 因为自编内核加载不了 WSL 自带的模块），并用 zstd 压缩。改动太多曾导致内核无法启动。
set -euo pipefail

WORK="${WORK:-$HOME/wsl-kernel}"
WIN_OUT="${WIN_OUT:-/mnt/c/wsl-kernel}"
JOBS="${JOBS:-$(nproc)}"

TAG="${1:-}"
if [[ -z "$TAG" ]]; then
  # 例：6.6.87.2-microsoft-standard-WSL2  ->  linux-msft-wsl-6.6.87.2
  VER="$(uname -r | sed -E 's/^([0-9]+(\.[0-9]+)+).*/\1/')"
  TAG="linux-msft-wsl-${VER}"
fi
echo "==> 使用内核标签: $TAG"

if [[ "${SKIP_APT:-0}" != "1" ]]; then
  echo "==> 安装编译依赖（需要 sudo 密码）"
  sudo apt-get update
  sudo apt-get install -y build-essential flex bison bc libssl-dev libelf-dev dwarves python3 cpio git zstd
fi

mkdir -p "$WORK"
cd "$WORK"
SRC="WSL2-Linux-Kernel-${TAG}"
if [[ ! -d "$SRC" ]]; then
  echo "==> 下载内核源码"
  git clone --depth 1 --branch "$TAG" https://github.com/microsoft/WSL2-Linux-Kernel.git "$SRC"
fi
cd "$SRC"

# 新版本配置在 arch/x86/configs/config-wsl，旧版本在 Microsoft/config-wsl
if [[ -f arch/x86/configs/config-wsl ]]; then
  cp arch/x86/configs/config-wsl .config
else
  cp Microsoft/config-wsl .config
fi

echo "==> 打开 Redroid 需要的内核选项"
C=./scripts/config
# 旧内核（< 5.19）才有 CONFIG_ANDROID，新内核里这一项已删除，打开它不会出错
$C --enable ANDROID
$C --enable ANDROID_BINDER_IPC
$C --enable ANDROID_BINDERFS
$C --set-str ANDROID_BINDER_DEVICES "binder,hwbinder,vndbinder"
$C --enable DMABUF_HEAPS
$C --enable DMABUF_HEAPS_SYSTEM
# 不开 ashmem：新内核已删除它，Redroid 改用 memfd（start_instances.sh 里的 androidboot.use_memfd=true）
# Docker 需要的网桥和防火墙。WSL 默认配置里这些是模块（=m），自编内核没有对应的
# 模块文件可加载，Docker 会报 "Failed to create bridge docker0"，所以改成编进内核。
DOCKER_OPTS="BRIDGE BRIDGE_NETFILTER
  IP_NF_IPTABLES IP_NF_FILTER IP_NF_MANGLE IP_NF_NAT IP_NF_RAW IP_NF_TARGET_MASQUERADE
  IP6_NF_IPTABLES IP6_NF_FILTER IP6_NF_MANGLE IP6_NF_NAT IP6_NF_RAW IP6_NF_TARGET_MASQUERADE
  NETFILTER_XT_MATCH_ADDRTYPE NETFILTER_XT_MATCH_CONNTRACK NETFILTER_XT_MATCH_MULTIPORT
  NETFILTER_XT_MATCH_COMMENT NETFILTER_XT_MARK NETFILTER_XT_NAT NETFILTER_XT_TARGET_MASQUERADE
  NFT_COMPAT NFT_CT NFT_NAT NFT_MASQ VETH OVERLAY_FS"
# 新内核（6.10 以后）把旧式 iptables 单独分出来，要先打开它，下面的 IP_NF_* 才能设成 =y；旧内核没有这两项，不影响
$C --enable IP_NF_IPTABLES_LEGACY
$C --enable IP6_NF_IPTABLES_LEGACY
for o in $DOCKER_OPTS; do $C --enable "$o"; done
# 试验项：安卓的 netd 和 NetworkStats 会用到 BPF 流量统计、PF_KEY、xfrm 和一组 iptables 匹配。
# WSL 默认配置里它们多数是模块（=m），自编内核加载不到，安卓里会报 Operation not permitted。
# 怀疑这和待机时 system_server 因 NetworkStats 崩溃有关，所以给一个开关编进内核。
ANDROID_NET_OPTS="NET_KEY XFRM_USER INET_ESP INET6_ESP
  NETFILTER_XT_MATCH_BPF NETFILTER_XT_MATCH_OWNER NETFILTER_XT_MATCH_QUOTA
  NETFILTER_XT_MATCH_SOCKET NETFILTER_XT_MATCH_STATISTIC NETFILTER_XT_MATCH_PKTTYPE
  NETFILTER_XT_MATCH_POLICY NETFILTER_XT_MATCH_LENGTH NETFILTER_XT_MATCH_LIMIT
  NETFILTER_XT_MATCH_MARK NETFILTER_XT_MATCH_CONNMARK NETFILTER_XT_CONNMARK
  NETFILTER_XT_TARGET_CONNMARK NETFILTER_XT_TARGET_IDLETIMER NETFILTER_XT_TARGET_NFLOG
  NETFILTER_XT_TARGET_CT IP_NF_MATCH_RPFILTER IP6_NF_MATCH_RPFILTER
  IP_NF_TARGET_REJECT IP6_NF_TARGET_REJECT NET_CLS_BPF NET_ACT_BPF NET_SCH_INGRESS TUN"
if [[ "${ANDROID_NET:-0}" == "1" ]]; then
  echo "   ANDROID_NET=1：同时编进安卓网络相关选项（试验）"
  for o in $ANDROID_NET_OPTS; do $C --enable "$o"; done
else
  ANDROID_NET_OPTS=""
fi
# zstd 压缩，内核文件更小
$C --disable KERNEL_GZIP
$C --enable KERNEL_ZSTD
$C --set-str LOCALVERSION "-microsoft-standard-WSL2-redroid"
make olddefconfig >/dev/null

echo "==> 检查选项是否生效"
fail=0
for opt in CONFIG_ANDROID_BINDER_IPC CONFIG_ANDROID_BINDERFS CONFIG_DMABUF_HEAPS CONFIG_DMABUF_HEAPS_SYSTEM \
           CONFIG_KERNEL_ZSTD $(for o in $DOCKER_OPTS $ANDROID_NET_OPTS; do echo "CONFIG_$o"; done); do
  if grep -q "^${opt}=y" .config; then echo "   $opt=y"; else echo "   缺少 $opt"; fail=1; fi
done
grep '^CONFIG_ANDROID_BINDER_DEVICES' .config || true
[[ $fail == 0 ]] || { echo "内核选项没有全部打开，停止。"; exit 1; }

if [[ "${CONFIG_ONLY:-0}" == "1" ]]; then echo "CONFIG_ONLY=1，只检查配置，不编译。"; exit 0; fi

echo "==> 开始编译（$JOBS 线程，4 核大约 25 分钟）"
make -j"$JOBS" bzImage
cp arch/x86/boot/bzImage "$WORK/bzImage-redroid"
echo "==> 内核已生成: $WORK/bzImage-redroid"

if [[ -d /mnt/c ]]; then
  mkdir -p "$WIN_OUT"
  cp arch/x86/boot/bzImage "$WIN_OUT/bzImage-redroid.new"
  echo "==> 已复制到 Windows: C:\\wsl-kernel\\bzImage-redroid.new"
  echo
  echo "下一步："
  echo "  1. 把 windows\\wslconfig.example 复制成 %UserProfile%\\.wslconfig（第一次需要）"
  echo "  2. 在 Windows 上运行 windows\\install_kernel.bat（会关闭 WSL 并替换内核）"
  echo "  3. 重新打开 Ubuntu，运行 bash check_kernel.sh"
fi
