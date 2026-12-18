#!/usr/bin/env bash
# 停止所有 redroid-* 实例（数据保留在 redroid-data-* 卷里）。
# 加 --rm 参数会删除容器（数据卷仍保留；要连数据一起删，再运行 docker volume rm redroid-data-1 ...）。
set -euo pipefail
names=$(docker ps -a --format '{{.Names}}' | grep '^redroid-' || true)
[[ -z "$names" ]] && { echo "没有 redroid 实例"; exit 0; }
docker stop $names
[[ "${1:-}" == "--rm" ]] && docker rm $names
echo "已停止: $names"
