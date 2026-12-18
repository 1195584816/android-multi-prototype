@echo off
chcp 65001 >nul
rem 连接 WSL 里的 Redroid 实例（端口 5556、5557、5558）。
rem 用法：connect_adb.bat [实例数，默认 3] [起始端口，默认 5556]
rem 需要先设置 SCRCPY_DIR 为 scrcpy 解压目录，例如：
rem   set SCRCPY_DIR=C:\tools\scrcpy-win64-v5.1
setlocal enabledelayedexpansion

if "%SCRCPY_DIR%"=="" set SCRCPY_DIR=C:\tools\scrcpy-win64-v5.1
set ADB="%SCRCPY_DIR%\adb.exe"
if not exist %ADB% (
  echo 找不到 %ADB%，请先设置 SCRCPY_DIR 为 scrcpy 的解压目录。
  exit /b 1
)

set N=%1
if "%N%"=="" set N=3
set BASE=%2
if "%BASE%"=="" set BASE=5556

%ADB% start-server
for /L %%i in (1,1,%N%) do (
  set /a PORT=%BASE%+%%i-1
  %ADB% connect 127.0.0.1:!PORT!
)
echo.
%ADB% devices
