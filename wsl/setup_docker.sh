#!/usr/bin/env bash
# 在 WSL2 的 Ubuntu 里运行：安装 Docker（直接装在 Ubuntu 里，比 Docker Desktop 省内存），
# 并检查当前内核是否支持 Redroid。
set -euo pipefail

if ! command -v docker >/dev/null; then
  echo "==> 安装 docker.io（需要 sudo 密码）"
  sudo apt-get update
  sudo apt-get install -y docker.io
  sudo usermod -aG docker "$USER"
  echo "已把你加入 docker 组。请关掉这个 Ubuntu 窗口再重新打开，之后不用 sudo 也能运行 docker。"
fi

# 新版 WSL 默认开启 systemd，docker 会自动启动；没有 systemd 时手动启动
if ! sudo docker info >/dev/null 2>&1; then
  sudo service docker start || true
fi

bash "$(dirname "$0")/check_kernel.sh"
