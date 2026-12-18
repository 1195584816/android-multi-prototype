#!/usr/bin/env bash
# 检查当前 WSL 内核是否满足 Redroid 的要求。
ok=1
echo "当前内核: $(uname -r)"
if grep -qw binder /proc/filesystems; then
  echo "  [好] binderfs 可用"
else
  echo "  [缺] 没有 binderfs：需要先用 build_wsl_kernel.sh 编译内核，并在 .wslconfig 里指定它"
  ok=0
fi
if [[ -e /dev/dma_heap/system ]]; then
  echo "  [好] dma_heap 可用"
else
  echo "  [缺] 没有 /dev/dma_heap/system：安卓的视频编解码会失败（投屏用得到）"
  ok=0
fi
if [[ $ok == 1 ]]; then echo "内核检查通过，可以运行 start_instances.sh"; else exit 1; fi
