@echo off
chcp 65001 >nul
rem 打开多开管理界面。第一次先在项目目录运行：pip install -r requirements.txt
rem 需要 scrcpy 解压目录，默认 C:\tools\scrcpy-win64-v5.1，不同的话先 set SCRCPY_DIR=你的目录
rem 装了多个 WSL 发行版时，可以 set WSL_DISTRO=Ubuntu 指定装 Docker 的那个
setlocal
if "%SCRCPY_DIR%"=="" set SCRCPY_DIR=C:\tools\scrcpy-win64-v5.1
cd /d "%~dp0.."
python manager\manager_app.py --scrcpy-dir "%SCRCPY_DIR%" %*
if errorlevel 1 (
  echo.
  echo 管理界面异常退出。没装依赖的话运行：pip install -r requirements.txt
  pause
)
