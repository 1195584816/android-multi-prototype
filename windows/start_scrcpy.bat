@echo off
chcp 65001 >nul
rem 为每个实例打开一个低码率的 scrcpy 投屏窗口，只用来看画面。
rem 用法：start_scrcpy.bat [实例数，默认 3] [起始端口，默认 5556]
rem 调优：MAX_SIZE（默认 540）、BITRATE（默认 1M）、MAXFPS（默认 20）。电脑没有独立显卡时，开得越多每个窗口越卡
setlocal enabledelayedexpansion

if "%SCRCPY_DIR%"=="" set SCRCPY_DIR=C:\tools\scrcpy-win64-v5.1
if "%MAX_SIZE%"=="" set MAX_SIZE=540
if "%BITRATE%"=="" set BITRATE=1M
if "%MAXFPS%"=="" set MAXFPS=20

set N=%1
if "%N%"=="" set N=3
set BASE=%2
if "%BASE%"=="" set BASE=5556

for /L %%i in (1,1,%N%) do (
  set /a PORT=%BASE%+%%i-1
  start "" "%SCRCPY_DIR%\scrcpy.exe" -s 127.0.0.1:!PORT! ^
    --max-size %MAX_SIZE% --video-bit-rate %BITRATE% --max-fps %MAXFPS% ^
    --video-codec h264 --no-audio --window-title "inst%%i 127.0.0.1:!PORT!" ^
    --window-width 300
)
