#!/usr/bin/env bash
# 在 WSL2 的 Ubuntu 里运行：看护所有 redroid-* 实例。
# 每隔 INTERVAL 秒检查一次安卓的 system_server 是否在运行，连续 2 次不在就：
#   1. 把崩溃日志、内核日志、是否被内存上限杀掉 保存到 ~/redroid-crash-logs/
#   2. docker restart 这个实例
# 第 6 版（报告 6.2）：另外每 GFX_EVERY 次检查（默认 3 次，约 30 秒）在实例里截一次图，
#   截图报“gralloc-mapper is missing”或异常退出时，说明安卓的图形内存模块坏了（缩略图会花屏），
#   连续 2 次就同样保存日志（另外摘出图形相关的报错）并重启。
# 第 8 版：定时记录一行指标到 $LOG_DIR/metrics-实例名.csv（第 9 版起按时钟每 METRICS_INTERVAL 秒一行，默认 30 秒；
#   第 10 版起几台同时采集，记同一个计划时间）：
#   宿主机可用内存、实例内存用量、surfaceflinger 打开的文件数和内存、图形内存分配服务的进程号和打开的文件数。
#   出事保存日志时，把出事前的指标、dumpsys SurfaceFlinger、dumpsys meminfo 一起存下，
#   并写一份 metrics-summary.txt，帮助判断是内存不够还是图形服务自己的问题（查第 5 版报告的 15 分钟花屏）。
# 一控多程序会自动发现实例恢复并重新连上，不用手动操作。
# 用法：bash watchdog.sh            （按 Ctrl+C 停止）
#      INTERVAL=10 NO_RESTART=1 bash watchdog.sh   （只记录不重启）
#      GFX_EVERY=0 bash watchdog.sh                （不做截图检查）
#      METRICS_INTERVAL=0 bash watchdog.sh         （不记录指标）
#      METRICS_INTERVAL=60 bash watchdog.sh        （每 60 秒记一行）
set -uo pipefail

INTERVAL="${INTERVAL:-10}"
NO_RESTART="${NO_RESTART:-0}"
GFX_EVERY="${GFX_EVERY:-3}"
# 第 9 版（报告 6.3）：第 8 版按“每 3 轮”记，每轮除了等 10 秒还要花检查的时间，实际间隔变成 39 到 40 秒。
# 现在按时钟排：每台到点就记，主循环也扣掉检查用掉的时间再等。
# METRICS_EVERY 是旧的按轮数的方式，只在测试里用（设了它就不按时钟）。
METRICS_INTERVAL="${METRICS_INTERVAL:-30}"
METRICS_EVERY="${METRICS_EVERY:-0}"
MAX_ROUNDS="${MAX_ROUNDS:-0}"   # 测试用：检查这么多轮后退出，0 表示一直运行
LOG_DIR="${LOG_DIR:-$HOME/redroid-crash-logs}"
mkdir -p "$LOG_DIR"
declare -A FAILS BOOTED GFX_FAILS
ROUND=0

alive() {  # 返回 0 表示 system_server 在运行
  local pid
  pid=$(timeout 8 docker exec "$1" /system/bin/pidof system_server 2>/dev/null | tr -d '\r')
  [[ -n "$pid" ]]
}

gfx_ok() {  # 返回 0 表示截图正常
  local out rc
  out=$(timeout 15 docker exec "$1" /system/bin/screencap -p /data/local/tmp/watchdog.png 2>&1)
  rc=$?
  timeout 5 docker exec "$1" /system/bin/rm -f /data/local/tmp/watchdog.png >/dev/null 2>&1
  if (( rc != 0 )) || grep -qiE 'gralloc|mapper|abort' <<<"$out"; then
    GFX_REASON="退出码 $rc：$(head -c 200 <<<"$out" | tr '\n' ' ')"
    return 1
  fi
  return 0
}

host_mem_kb() {  # 宿主机（WSL）可用内存，单位 KB
  awk '/^MemAvailable:/ {print $2}' /proc/meminfo 2>/dev/null
}

record_metrics() {  # 记一行指标：时间,宿主机可用MB,实例内存MB,sf打开文件数,sfRSS_MB,分配服务进程号,分配服务打开文件数
  # 第 10 版：第二个参数是这一轮计划的时间（几台同时采集、记同一个时间），不写就用当前时间
  local name=$1 stamp=${2:-$(date +%F_%T)} file="$LOG_DIR/metrics-$1.csv" line host kb
  [[ -f "$file" ]] || echo "时间,宿主机可用MB,实例内存MB,surfaceflinger打开文件数,surfaceflinger内存MB,图形分配服务进程号,图形分配服务打开文件数" > "$file"
  kb=$(host_mem_kb)
  host=$(( ${kb:-0} / 1024 ))
  line=$(timeout 10 docker exec "$name" /system/bin/sh -c '
    sf=$(pidof surfaceflinger)
    al=""
    for n in android.hardware.graphics.allocator@4.0-service android.hardware.graphics.allocator@3.0-service \
             android.hardware.graphics.allocator@2.0-service; do al=$(pidof $n) && break; done
    al=${al%% *}
    mem=$(cat /sys/fs/cgroup/memory.current 2>/dev/null || cat /sys/fs/cgroup/memory/memory.usage_in_bytes 2>/dev/null)
    sffd=$(ls /proc/$sf/fd 2>/dev/null | wc -l)
    sfrss=$(grep VmRSS /proc/$sf/status 2>/dev/null | tr -s " " | cut -d" " -f2)
    alfd=$(ls /proc/$al/fd 2>/dev/null | wc -l)
    echo "$((${mem:-0} / 1048576)),${sffd:-0},$((${sfrss:-0} / 1024)),${al:-0},${alfd:-0}"
  ' 2>/dev/null | tr -d '\r')
  [[ -n "$line" ]] || line=",,,,"
  echo "$stamp,$host,$line" >> "$file"
  # 只留最近 3000 行（30 秒一行，约 25 小时）
  if (( $(wc -l < "$file") > 3500 )); then
    { head -n 1 "$file"; tail -n 3000 "$file"; } > "$file.tmp" && mv "$file.tmp" "$file"
  fi
}

summarize_metrics() {  # 根据出事前的指标写一份中文判断
  local csv=$1
  awk -F, 'NR > 1 && $2 != "" {
      n++; if (n == 1) { h0 = $2; m0 = $3; f0 = $4; r0 = $5; a0 = $6 }
      h1 = $2; m1 = $3; f1 = $4; r1 = $5; a1 = $6; if ($6 != a0 && $6 != "") restarts++
      if (hmin == "" || $2 < hmin) hmin = $2 }
    END {
      if (n < 2) { print "出事前的指标不足两条，没法判断趋势（看护刚启动或没开指标记录）。"; exit }
      printf "出事前 %d 条指标：\n", n
      printf "  宿主机可用内存：%s MB -> %s MB（最低 %s MB）\n", h0, h1, hmin
      printf "  实例内存用量：%s MB -> %s MB\n", m0, m1
      printf "  surfaceflinger 打开的文件数：%s -> %s，内存 %s MB -> %s MB\n", f0, f1, r0, r1
      printf "  图形分配服务进程号：%s -> %s%s\n", a0, a1, (restarts ? "（中途换过进程，说明它重启过）" : "")
      if (hmin < 500) print "判断：宿主机可用内存曾低于 500 MB，更像是内存不够（可以少开一台，或调大 .wslconfig 的 memory）。"
      else if (f1 - f0 > 200 || r1 - r0 > 200) print "判断：宿主机内存还有余量，但 surfaceflinger 的文件数或内存一直在涨，更像是图形服务自己的问题（泄漏）。"
      else print "判断：内存和图形服务的指标都没有明显变化，可能是突然崩溃，请把整个文件夹发给作者。"
    }' "$csv"
}

save_logs() {
  local name=$1 dir
  dir="$LOG_DIR/$name-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$dir"
  docker inspect --format 'OOMKilled={{.State.OOMKilled}} Status={{.State.Status}} Restarts={{.RestartCount}}' \
    "$name" > "$dir/state.txt" 2>&1
  docker stats --no-stream "$name" > "$dir/stats.txt" 2>&1
  timeout 20 docker exec "$name" /system/bin/logcat -b crash -d > "$dir/logcat-crash.txt" 2>&1
  timeout 20 docker exec "$name" /system/bin/logcat -d -t 2000 > "$dir/logcat-tail.txt" 2>&1
  docker logs --tail 300 "$name" > "$dir/docker-logs.txt" 2>&1
  (sudo -n dmesg 2>/dev/null || dmesg 2>/dev/null) | tail -n 300 > "$dir/dmesg-tail.txt"
  free -m > "$dir/free.txt" 2>&1
  # 第 4 版：单独摘出网络统计相关的报错，方便判断是不是内核缺功能
  grep -E 'TrafficController|BpfNetworkStats|NetworkStats|PF_KEY|bpfloader|Operation not permitted' \
    "$dir/logcat-tail.txt" "$dir/logcat-crash.txt" > "$dir/netstats-errors.txt" 2>/dev/null
  # 第 6 版：图形相关的报错（截图花屏时看这里）
  grep -iE 'gralloc|mapper|allocator|SurfaceFlinger|hwcomposer|lowmemorykiller|lmkd' \
    "$dir/logcat-tail.txt" "$dir/logcat-crash.txt" > "$dir/graphics-errors.txt" 2>/dev/null
  timeout 10 docker exec "$name" /system/bin/ps -A > "$dir/ps.txt" 2>&1
  # 第 8 版：出事前的指标和图形、内存现场
  if [[ -f "$LOG_DIR/metrics-$name.csv" ]]; then
    { head -n 1 "$LOG_DIR/metrics-$name.csv"; tail -n 60 "$LOG_DIR/metrics-$name.csv" | grep -v '^时间'; } \
      > "$dir/metrics-before.csv"
    summarize_metrics "$dir/metrics-before.csv" > "$dir/metrics-summary.txt"
  fi
  timeout 20 docker exec "$name" /system/bin/dumpsys SurfaceFlinger > "$dir/surfaceflinger.txt" 2>&1
  timeout 30 docker exec "$name" /system/bin/dumpsys meminfo > "$dir/meminfo.txt" 2>&1
  cat /proc/meminfo > "$dir/host-meminfo.txt" 2>&1
  echo "$dir"
}

restart_or_note() {
  local name=$1
  if [[ "$NO_RESTART" != "1" ]]; then
    docker restart "$name" >/dev/null && echo "$(date +%T) $name 已重启，等它开机后一控多会自动重连"
    BOOTED[$name]=0
  fi
}

NEXT_TICK=0
echo "==> 开始看护，每 ${INTERVAL} 秒检查一次，日志保存在 $LOG_DIR"
while true; do
  ROUND=$((ROUND + 1))
  ROUND_START=$(date +%s)
  ALIVE_NOW=()
  for name in $(docker ps --format '{{.Names}}' | grep '^redroid-' | sort); do
    # 刚启动、还没开过机的不算（开过机以后 adb 卡死也算失败）
    if [[ "${BOOTED[$name]:-0}" != "1" ]]; then
      [[ "$(timeout 8 docker exec "$name" /system/bin/getprop sys.boot_completed 2>/dev/null | tr -d '\r')" == "1" ]] \
        && BOOTED[$name]=1 || continue
    fi
    if alive "$name"; then
      FAILS[$name]=0
      if (( METRICS_EVERY > 0 )); then
        (( ROUND % METRICS_EVERY == 0 )) && record_metrics "$name"
      else
        ALIVE_NOW+=("$name")
      fi
      if (( GFX_EVERY > 0 && ROUND % GFX_EVERY == 0 )); then
        if gfx_ok "$name"; then
          GFX_FAILS[$name]=0
        else
          GFX_FAILS[$name]=$(( ${GFX_FAILS[$name]:-0} + 1 ))
          echo "$(date +%T) $name 截图出错（第 ${GFX_FAILS[$name]} 次）：$GFX_REASON"
          if (( GFX_FAILS[$name] >= 2 )); then
            dir=$(save_logs "$name")
            echo "$GFX_REASON" > "$dir/screencap-error.txt"
            echo "$(date +%T) $name 图形服务异常，日志已保存到 $dir（先看 metrics-summary.txt 和 graphics-errors.txt）"
            restart_or_note "$name"
            GFX_FAILS[$name]=0
          fi
        fi
      fi
      continue
    fi
    FAILS[$name]=$(( ${FAILS[$name]:-0} + 1 ))
    echo "$(date +%T) $name 的 system_server 不在运行（第 ${FAILS[$name]} 次）"
    if (( FAILS[$name] >= 2 )); then
      dir=$(save_logs "$name")
      echo "$(date +%T) $name 日志已保存到 $dir"
      grep -q "OOMKilled=true" "$dir/state.txt" && echo "           注意：$name 是被内存上限杀掉的，可以调大 MEM 或 MEM_SWAP"
      restart_or_note "$name"
      FAILS[$name]=0
    fi
  done
  # 第 10 版（第 9 版报告 5.2）：到了计划时间，几台同时采集指标，记同一个计划时间，
  # 不再一台等一台（以前后两台会出现 33 秒、27 秒交替）。计划按时钟往后排，长时间运行也不会越拖越慢。
  if (( METRICS_EVERY == 0 && METRICS_INTERVAL > 0 && ${#ALIVE_NOW[@]} > 0 )); then
    now=$(date +%s)
    (( NEXT_TICK <= 0 )) && NEXT_TICK=$now
    if (( now >= NEXT_TICK )); then
      stamp=$(date -d "@$NEXT_TICK" +%F_%T)
      for name in "${ALIVE_NOW[@]}"; do record_metrics "$name" "$stamp" & done
      wait
      while (( NEXT_TICK <= now )); do NEXT_TICK=$(( NEXT_TICK + METRICS_INTERVAL )); done
    fi
  fi
  if (( MAX_ROUNDS > 0 && ROUND >= MAX_ROUNDS )); then
    break
  fi
  # 扣掉这一轮检查用掉的时间，保持大约每 INTERVAL 秒一轮
  left=$(( INTERVAL - ($(date +%s) - ROUND_START) ))
  (( left < 1 && INTERVAL > 0 )) && left=1
  (( left > 0 )) && sleep "$left"
done
