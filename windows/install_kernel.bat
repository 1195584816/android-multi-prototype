@echo off
chcp 65001 >nul
rem 安装（或更新）自己编译的 WSL 内核。
rem WSL 运行时内核文件被占用，不能直接覆盖，所以编译脚本先把新内核放成 bzImage-redroid.new，
rem 这个脚本会：关闭 WSL -> 旧内核改名为 .old -> 新内核改名为正式文件名。
rem 用法：双击运行；无人值守时加参数 /y 跳过确认：install_kernel.bat /y
rem 新内核启动不了时的恢复方法：
rem   wsl --shutdown，然后把 C:\wsl-kernel\bzImage-redroid.old 改回 bzImage-redroid；
rem   或者把 %USERPROFILE%\.wslconfig 里的 kernel= 那一行前面加 # 暂时用回自带内核。
setlocal
set KDIR=C:\wsl-kernel
if exist "%KDIR%\bzImage-redroid.new" goto have_new
echo 没有找到 %KDIR%\bzImage-redroid.new ，请先在 Ubuntu 里运行 wsl/build_wsl_kernel.sh
exit /b 1

:have_new
if not exist "%USERPROFILE%\.wslconfig" echo 提示：还没有 %USERPROFILE%\.wslconfig ，请先把 wslconfig.example 复制过去，否则新内核不会被使用。
echo 接下来会关闭 WSL（所有 Ubuntu 窗口和 Docker 容器都会停止），然后换上新内核。
if /i not "%~1"=="/y" pause
wsl --shutdown <nul
rem 等 WSL 完全退出。不用 timeout 命令：输入被重定向时它会报 "Input redirection is not supported" 而且不等待
ping -n 4 127.0.0.1 >nul

if not exist "%KDIR%\bzImage-redroid" goto install_new
if exist "%KDIR%\bzImage-redroid.old" del "%KDIR%\bzImage-redroid.old"
set TRIES=0
:retry_old
move /y "%KDIR%\bzImage-redroid" "%KDIR%\bzImage-redroid.old" >nul 2>&1 && goto install_new
set /a TRIES+=1
if %TRIES% geq 5 goto fail_old
ping -n 3 127.0.0.1 >nul
goto retry_old

:fail_old
echo 旧内核文件改名失败，可能 WSL 还没完全关闭，请稍等几秒再运行一次。
exit /b 1

:install_new
move /y "%KDIR%\bzImage-redroid.new" "%KDIR%\bzImage-redroid" >nul
if errorlevel 1 (
  echo 新内核改名失败。
  exit /b 1
)
echo 已换上新内核。现在打开 Ubuntu，运行 uname -r ，结尾应该是 -redroid。
echo 然后运行 bash check_kernel.sh 确认 binder 和 dma_heap 都正常。
