#!/usr/bin/env bash
# 停止本程序的实例 redroid-1、redroid-2……（数据保留在数据卷里）。
# 加 --rm 参数会删除容器（数据卷仍保留；要连数据一起删，再运行 docker volume rm redroid-data-1 ...）。
# 第 10 版：只管名字是 redroid-数字 的容器，你自己另开的测试容器（例如 redroid-houdini-test）不会被停掉或删掉。
#   想连它们一起停：ALL=1 bash stop_instances.sh --rm
set -euo pipefail
pattern='^redroid-[0-9]+$'
[[ "${ALL:-0}" == "1" ]] && pattern='^redroid-'
names=$(docker ps -a --format '{{.Names}}' | grep -E "$pattern" || true)
[[ -z "$names" ]] && { echo "没有 redroid 实例"; exit 0; }
docker stop $names
[[ "${1:-}" == "--rm" ]] && docker rm $names
echo "已停止: $names"
