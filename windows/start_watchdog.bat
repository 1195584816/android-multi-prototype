@echo off
chcp 65001 >nul
rem 在后台窗口里启动 WSL 中的实例看护脚本 wsl\watchdog.sh（最小化运行，关掉那个窗口就停止）。
rem 用法：start_watchdog.bat          正常看护（崩溃时存日志并重启实例）
rem       start_watchdog.bat norestart 只记录日志，不重启实例
rem 用 wsl -e 直接传参数，不经过 PowerShell 和 bash -c，路径里的引号不会丢。
setlocal
set SCRIPT=%~dp0..\wsl\watchdog.sh
if not exist "%SCRIPT%" (
  echo 找不到 %SCRIPT%
  exit /b 1
)
for /f "usebackq delims=" %%p in (`wsl -e wslpath -a "%SCRIPT%"`) do set WSL_SCRIPT=%%p
if "%WSL_SCRIPT%"=="" (
  echo 无法转换路径，请确认 WSL 能正常打开。
  exit /b 1
)
set NR=0
if /i "%~1"=="norestart" set NR=1
start "redroid watchdog" /min wsl -e env NO_RESTART=%NR% bash "%WSL_SCRIPT%"
echo 看护脚本已在最小化窗口中启动：%WSL_SCRIPT%
echo 日志保存在 WSL 里的 ~/redroid-crash-logs/
