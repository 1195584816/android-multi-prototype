#!/usr/bin/env bash
# 在 WSL2 的 Ubuntu 里运行：启动 N 个 Redroid 安卓实例。
# 用法：bash start_instances.sh [实例数，默认 3]
# 可用环境变量调整（括号里是默认值）：
#   IMAGE (redroid/redroid:12.0.0-latest)   CPUS (2)   MEM (2g)   MEM_SWAP (3g，内存加交换的总上限)
#   MAIN_CPUS (同 CPUS)：只给第 1 台（一控多的主控、要给预览编码）多分一点 CPU，例如 MAIN_CPUS=3
#   WIDTH (720) HEIGHT (1280) DPI (320) FPS (20)   BASE_PORT (5556)
#   MIRROR (空)：Docker Hub 下载超时时填镜像站域名，例如 MIRROR=你用的镜像站域名，
#          会从镜像站下载再改回原名。
#   NDK (0)：设为 1 时给实例加上 ARM 转译的启动参数（第 5 版）。只有 ARM 版本的应用（比如 QQ音乐）
#          要用。必须同时把 IMAGE 换成自己做好的带 libndk_translation 的镜像，见 README“装 ARM 应用”。
#          NDK=1 时数据卷默认换成 redroid-ndk-data-*，免得和普通镜像的数据混在一起。
#   ARM_BRIDGE (none)：第 9 版。ARM 转译方式：none（官方镜像，不能运行只有 ARM 版本的应用）、
#          ndk（等于 NDK=1）、houdini（带 Houdini 的镜像，能运行只带 32 位 ARM 库的应用，比如 QQ音乐）。
#          houdini 时必须把 IMAGE 设成你自己找来、确认过来源和许可的带 Houdini 的镜像；本程序不提供也不下载
#          这类镜像。启动参数是第 8 版测试报告 4.8 里实测有效的那一组。数据卷默认换成 redroid-houdini-data-*。
#   DATA_PREFIX (redroid-data，NDK=1 时 redroid-ndk-data，houdini 时 redroid-houdini-data)：数据卷名字的前缀
#   WEBGL_COMPAT (1)：第 10 版。1 = 开机后写入 /data/local/tmp/webview-command-line，让系统 WebView 忽略 GPU 黑名单，
#          网页和应用里的 H5 小游戏能用 WebGL1（第 9 版报告 3.8：QQ音乐直播间小游戏一直“加载中”就是这个原因）。
#          只对之后启动的应用生效；0 = 删掉这个文件（只删本程序写的那一行），恢复 WebView 默认。
#   RESAMPLE (0)：第 6 版。0 = 关闭安卓的触摸重采样（ro.input.resampling=0），各台按同一串事件
#          算出的手指位置不再受各自帧节拍影响，一控多更一致；设为 1 保持安卓默认（开着）。
# 注意：这些参数只对新建的实例生效。已有实例要先 bash stop_instances.sh --rm 再运行本脚本
#      （安卓里的数据在 redroid-data-* 卷里，删容器不会丢）。
# 第 i 个实例的 adb 端口是 BASE_PORT+i-1，即 5556、5557、5558。
# 不用 5555 是为了避开安卓模拟器常用的端口。
set -euo pipefail

N="${1:-3}"
IMAGE="${IMAGE:-redroid/redroid:12.0.0-latest}"
CPUS="${CPUS:-2}"
MAIN_CPUS="${MAIN_CPUS:-$CPUS}"
MEM="${MEM:-2g}"
MEM_SWAP="${MEM_SWAP:-3g}"
MIRROR="${MIRROR:-}"
WIDTH="${WIDTH:-720}"
HEIGHT="${HEIGHT:-1280}"
DPI="${DPI:-320}"
FPS="${FPS:-20}"
BASE_PORT="${BASE_PORT:-5556}"
NDK="${NDK:-0}"
RESAMPLE="${RESAMPLE:-0}"
WEBGL_COMPAT="${WEBGL_COMPAT:-1}"
WEBGL_LINE="_ --ignore-gpu-blocklist"
WEBGL_FILE=/data/local/tmp/webview-command-line
ARM_BRIDGE="${ARM_BRIDGE:-none}"
[[ "$NDK" == "1" ]] && ARM_BRIDGE=ndk
[[ "$ARM_BRIDGE" == "ndk" ]] && NDK=1
case "$ARM_BRIDGE" in none|ndk|houdini) ;; *) echo "ARM_BRIDGE 只能是 none、ndk 或 houdini"; exit 2;; esac
if [[ "$ARM_BRIDGE" == "houdini" ]]; then
  if [[ "$IMAGE" == "redroid/redroid:12.0.0-latest" ]]; then
    echo "ARM_BRIDGE=houdini 要配合带 Houdini 的镜像使用：请用 IMAGE=镜像名 指定你自己准备的镜像"
    echo "（官方镜像里没有 Houdini；这类镜像是社区做的，来源和许可要你自己确认，本程序不提供）。"
    exit 2
  fi
  DATA_PREFIX="${DATA_PREFIX:-redroid-houdini-data}"
  # 第 8 版测试报告 4.8 实测有效的参数
  EXTRA_PROPS=(persist.sys.nativebridge=1
    ro.dalvik.vm.native.bridge=libhoudini.so
    ro.enable.native.bridge.exec=1
    ro.enable.native.bridge.exec64=1
    ro.product.cpu.abilist=x86,armeabi-v7a,armeabi,x86_64,arm64-v8a
    ro.product.cpu.abilist32=x86,armeabi-v7a,armeabi
    ro.product.cpu.abilist64=x86_64,arm64-v8a
    androidboot.redroid_virtual_wifi=1)
elif [[ "$NDK" == "1" ]]; then
  DATA_PREFIX="${DATA_PREFIX:-redroid-ndk-data}"
  if [[ "$IMAGE" == *64only* ]]; then
    # 安卓 12 只有 64 位的镜像（redroid-script 的说明里给的参数）
    EXTRA_PROPS=(androidboot.use_memfd=1
      ro.product.cpu.abilist=x86_64,arm64-v8a
      ro.product.cpu.abilist64=x86_64,arm64-v8a
      ro.dalvik.vm.isa.arm64=x86_64
      ro.enable.native.bridge.exec=1
      ro.dalvik.vm.native.bridge=libndk_translation.so)
  else
    # 安卓 11 镜像（redroid-script 说明里 libndk 唯一确认可用的版本）
    EXTRA_PROPS=(ro.product.cpu.abilist=x86_64,arm64-v8a,x86,armeabi-v7a,armeabi
      ro.product.cpu.abilist64=x86_64,arm64-v8a
      ro.product.cpu.abilist32=x86,armeabi-v7a,armeabi
      ro.dalvik.vm.isa.arm=x86
      ro.dalvik.vm.isa.arm64=x86_64
      ro.enable.native.bridge.exec=1
      ro.vendor.enable.native.bridge.exec=1
      ro.vendor.enable.native.bridge.exec64=1
      ro.dalvik.vm.native.bridge=libndk_translation.so
      ro.ndk_translation.version=0.2.3)
  fi
else
  DATA_PREFIX="${DATA_PREFIX:-redroid-data}"
  EXTRA_PROPS=()
fi

if [[ "$RESAMPLE" == "0" ]]; then
  # 新版安卓读 ro.input.resampling，较老的版本读 ro.input.noresample，两个都设，互不影响
  EXTRA_PROPS+=(ro.input.resampling=0 ro.input.noresample=1)
fi

bash "$(dirname "$0")/check_kernel.sh"

if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  if [[ "$ARM_BRIDGE" == "houdini" ]]; then
    echo "==> 下载你指定的镜像 $IMAGE"
    docker pull "$IMAGE" || { echo "下载失败。镜像要你自己准备好（docker pull 或 docker load），再运行本脚本。"; exit 1; }
  elif [[ "$NDK" == "1" ]]; then
    echo "本机没有镜像 $IMAGE。带 ARM 转译的镜像要先在本机做好（见 README“装 ARM 应用”），不能直接下载。"
    exit 1
  fi
  echo "==> 下载镜像 $IMAGE（约 800 MB，解压后约 2.8 GB）"
  if [[ -n "$MIRROR" ]]; then
    docker pull "$MIRROR/$IMAGE"
    docker tag "$MIRROR/$IMAGE" "$IMAGE"
  else
    docker pull "$IMAGE" || { echo "下载失败。网络慢的话可以加 MIRROR=镜像站域名 再试。"; exit 1; }
  fi
fi

for i in $(seq 1 "$N"); do
  name="redroid-$i"
  port=$((BASE_PORT + i - 1))
  if docker ps -a --format '{{.Names}}' | grep -qx "$name"; then
    used=$(docker inspect --format '{{.Config.Image}}' "$name" 2>/dev/null)
    if [[ -n "$used" && "$used" != "$IMAGE" ]]; then
      echo "==> 注意：$name 用的是镜像 $used，不是这次要求的 $IMAGE。"
      echo "    要换镜像先运行 bash stop_instances.sh --rm（安卓里的数据在数据卷里，不会丢），再运行本脚本。"
    fi
    echo "==> $name 已存在，直接启动（新参数不会生效，要生效先 bash stop_instances.sh --rm）"
    docker start "$name" >/dev/null
    continue
  fi
  cpus="$CPUS"; [[ $i == 1 ]] && cpus="$MAIN_CPUS"
  echo "==> 创建 $name （adb 端口 $port，${cpus} 核，内存 ${MEM}（加交换共 ${MEM_SWAP}），${WIDTH}x${HEIGHT}@${FPS}fps）"
  docker run -d --name "$name" --privileged \
    --cpus "$cpus" --memory "$MEM" --memory-swap "$MEM_SWAP" \
    -v "$DATA_PREFIX-$i:/data" \
    -p "$port:5555" \
    "$IMAGE" \
    androidboot.redroid_width="$WIDTH" \
    androidboot.redroid_height="$HEIGHT" \
    androidboot.redroid_dpi="$DPI" \
    androidboot.redroid_fps="$FPS" \
    androidboot.redroid_gpu_mode=guest \
    androidboot.use_memfd=true \
    "${EXTRA_PROPS[@]}" >/dev/null
done

echo
echo "==> 等待开机（第一次通常 30 到 90 秒）"
for i in $(seq 1 "$N"); do
  name="redroid-$i"
  for t in $(seq 1 60); do
    if [[ "$(docker exec "$name" /system/bin/getprop sys.boot_completed 2>/dev/null | tr -d '\r')" == "1" ]]; then
      echo "  $name 已开机"
      if [[ "$ARM_BRIDGE" == "houdini" ]] && ! docker exec "$name" /system/bin/ls /system/lib/libhoudini.so >/dev/null 2>&1; then
        echo "  注意：$name 里找不到 /system/lib/libhoudini.so，这个镜像可能不带 Houdini，32 位 ARM 应用仍然打不开"
      fi
      # 第 10 版：WebGL1 兼容模式（第 9 版报告 3.8）
      if [[ "$WEBGL_COMPAT" == "1" ]]; then
        docker exec "$name" /system/bin/sh -c "echo '$WEBGL_LINE' > $WEBGL_FILE && chmod 644 $WEBGL_FILE" \
          && echo "  $name 已打开 WebGL1 兼容模式" || echo "  注意：$name 没能打开 WebGL1 兼容模式"
      else
        docker exec "$name" /system/bin/sh -c "[ \"\$(cat $WEBGL_FILE 2>/dev/null)\" = '$WEBGL_LINE' ] && rm -f $WEBGL_FILE" || true
      fi
      break
    fi
    sleep 3
    [[ $t == 60 ]] && echo "  $name 3 分钟内没开机，请看日志： docker logs $name"
  done
done

echo
docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}' $(seq -f 'redroid-%g' 1 "$N")
echo
echo "完成。回到 Windows 运行 windows\\connect_adb.bat 连接这 $N 个实例。"
echo "建议另开一个 Ubuntu 窗口运行 bash watchdog.sh，实例崩溃时会自动保存日志并重启。"
