; AndroidMulti installer (NSIS 3, Unicode)
; Built by build_installer.sh, which defines STAGE (the staged files) and OUTFILE.
; Layout after install:
;   $INSTDIR\AndroidMulti.exe   double-click to start (GUI)
;   $INSTDIR\amctl.exe          command line (status / setup / sync / run / bench)
;   $INSTDIR\runtime\           bundled Python 3.12 with all libraries
;   $INSTDIR\app\               program files
;   $INSTDIR\kernel\            prebuilt WSL2 kernel with binder for redroid
;   $INSTDIR\scrcpy\            (only if scrcpy was bundled at build time)
;   $INSTDIR\images\            (only if a redroid image tar was bundled at build time)

Unicode true
ManifestDPIAware true
SetCompressor /SOLID lzma
RequestExecutionLevel admin

!ifndef STAGE
  !error "STAGE not defined"
!endif
!ifndef OUTFILE
  !define OUTFILE "AndroidMulti-Setup.exe"
!endif
!ifndef VERSION
  !define VERSION "0.10.0"
!endif

!define APPNAME "AndroidMulti"
!define APPNAME_CN "安卓多开同步"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPNAME}"

Name "${APPNAME_CN} ${VERSION}"
OutFile "${OUTFILE}"
InstallDir "$PROGRAMFILES64\${APPNAME}"
InstallDirRegKey HKLM "Software\${APPNAME}" "InstallDir"
BrandingText "${APPNAME} ${VERSION}"

!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!include "WinVer.nsh"

!define MUI_ICON "${STAGE}\icon.ico"
!define MUI_UNICON "${STAGE}\icon.ico"
!define MUI_ABORTWARNING

!define MUI_WELCOMEPAGE_TITLE "安装 ${APPNAME_CN}"
!define MUI_WELCOMEPAGE_TEXT "这个程序会安装多开管理界面、自带的 Python 和依赖、预先编好的 WSL 内核。$\r$\n$\r$\n安装前请确认：$\r$\n1. 电脑 BIOS 里的虚拟化（Intel VT-x 或 AMD SVM）已经打开，这一步只能你自己在 BIOS 里打开。$\r$\n2. 需要管理员权限。$\r$\n3. 如果电脑还没装 WSL，安装程序会自动装，装完要重启一次。$\r$\n$\r$\n重启后程序会自己打开“环境”页，接着完成剩下的设置（Ubuntu、换内核、Docker、镜像、scrcpy、启动实例）。"
!insertmacro MUI_PAGE_WELCOME
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE CheckOldInstall
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES

!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "现在打开 ${APPNAME_CN}（会自动进入“环境”页做剩下的设置）"
!define MUI_FINISHPAGE_RUN_FUNCTION LaunchApp
!define MUI_FINISHPAGE_TEXT "安装完成。$\r$\n$\r$\n如果这次装了 WSL，需要先重启电脑；重启后程序会自己打开，接着设置。"
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "SimpChinese"

Var NeedWsl

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "只支持 64 位 Windows 10 / 11。"
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "需要 Windows 10 2004（内部版本 19041）或更新的系统，WSL2 才能用。"
    Abort
  ${EndIf}
  SetRegView 64
FunctionEnd

; 第 9 版（报告 6.4）：以前装在 Program Files 里、这次装到别的目录时，提醒旧目录还在。
; 不自动删除，也不建议运行旧目录里的卸载程序（它会删掉新版本的卸载登记和开始菜单）。
Function CheckOldInstall
  StrCpy $0 "$PROGRAMFILES64\${APPNAME}"
  StrCmp $0 $INSTDIR old_done
  IfFileExists "$0\AndroidMulti.exe" 0 old_done
  MessageBox MB_YESNO|MB_ICONINFORMATION "发现旧版本还在：$0$\r$\n这次会装到：$INSTDIR$\r$\n$\r$\n装完以后桌面和开始菜单的图标都会指向新目录，旧目录里的程序不会再更新，容易打开错。建议装完后手动删除旧目录（不要运行旧目录里的 uninstall.exe，它会把新版本的开始菜单和卸载登记一起删掉）。$\r$\n$\r$\n要不要现在打开旧目录看看？" IDNO old_done
  ExecShell "open" "$0"
old_done:
FunctionEnd

; Start the app without admin rights: explorer.exe opens it as the normal user.
Function LaunchApp
  Exec '"$WINDIR\explorer.exe" "$INSTDIR\AndroidMulti.exe"'
FunctionEnd

Section "程序本体（必选）" SecMain
  SectionIn RO
  SetOutPath "$INSTDIR"
  File "${STAGE}\AndroidMulti.exe"
  File "${STAGE}\amctl.exe"
  File "${STAGE}\icon.ico"
  File "${STAGE}\README.md"
  File /nonfatal "${STAGE}\THIRD_PARTY.txt"
  SetOutPath "$INSTDIR\runtime"
  File /r "${STAGE}\runtime\*.*"
  SetOutPath "$INSTDIR\app"
  File /r "${STAGE}\app\*.*"
  SetOutPath "$INSTDIR\kernel"
  File "${STAGE}\kernel\*.*"
!ifdef WITH_SCRCPY
  SetOutPath "$INSTDIR\scrcpy"
  File /r "${STAGE}\scrcpy\*.*"
!endif
!ifdef WITH_IMAGE
  SetOutPath "$INSTDIR\images"
  File "${STAGE}\images\redroid.tar"
!endif

  SetOutPath "$INSTDIR"
  CreateDirectory "$SMPROGRAMS\${APPNAME_CN}"
  CreateShortcut "$SMPROGRAMS\${APPNAME_CN}\${APPNAME_CN}.lnk" "$INSTDIR\AndroidMulti.exe" "" "$INSTDIR\icon.ico"
  CreateShortcut "$SMPROGRAMS\${APPNAME_CN}\卸载.lnk" "$INSTDIR\uninstall.exe"

  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKLM "Software\${APPNAME}" "InstallDir" "$INSTDIR"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayName" "${APPNAME_CN}"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\icon.ico"
  WriteRegStr HKLM "${UNINST_KEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKLM "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKLM "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINST_KEY}" "NoRepair" 1
SectionEnd

Section "桌面快捷方式" SecDesktop
  CreateShortcut "$DESKTOP\${APPNAME_CN}.lnk" "$INSTDIR\AndroidMulti.exe" "" "$INSTDIR\icon.ico"
SectionEnd

Section "没有 WSL 时自动安装 WSL（需要重启一次）" SecWsl
  StrCpy $NeedWsl "0"
  ${DisableX64FSRedirection}
  IfFileExists "$SYSDIR\wsl.exe" 0 install_wsl
  nsExec::ExecToLog '"$SYSDIR\wsl.exe" --status'
  Pop $0
  ${If} $0 == "0"
    DetailPrint "WSL 已经装好，跳过。"
    Goto wsl_done
  ${EndIf}
install_wsl:
  DetailPrint "正在安装 WSL（Windows 自带功能，需要联网，可能要几分钟）……"
  nsExec::ExecToLog '"$SYSDIR\wsl.exe" --install --no-distribution'
  Pop $0
  ${If} $0 == "error"
  ${OrIf} $0 != "0"
    DetailPrint "wsl --install 返回 $0，改用启用系统功能的方式。"
    nsExec::ExecToLog '"$SYSDIR\dism.exe" /online /enable-feature /featurename:Microsoft-Windows-Subsystem-Linux /all /norestart'
    Pop $1
    nsExec::ExecToLog '"$SYSDIR\dism.exe" /online /enable-feature /featurename:VirtualMachinePlatform /all /norestart'
    Pop $2
    DetailPrint "启用 WSL 功能返回 $1，启用虚拟机平台返回 $2（0 或 3010 都算成功，3010 表示要重启）。"
  ${EndIf}
  StrCpy $NeedWsl "1"
  SetRebootFlag true
wsl_done:
  ${EnableX64FSRedirection}
  ${If} $NeedWsl == "1"
    ; after the reboot, open the app once for the remaining setup (runs as the normal user)
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\RunOnce" "${APPNAME}Setup" '"$INSTDIR\AndroidMulti.exe" --setup'
    DetailPrint "重启后会自动打开程序继续设置。"
  ${EndIf}
SectionEnd

LangString DESC_Main ${LANG_SIMPCHINESE} "管理界面、同步点击、脚本、自带 Python 和依赖、预先编好的 WSL 内核。"
LangString DESC_Desktop ${LANG_SIMPCHINESE} "在桌面放一个图标。"
LangString DESC_Wsl ${LANG_SIMPCHINESE} "电脑还没装 WSL 时，自动安装 WSL 和虚拟机平台。装完要重启一次。BIOS 虚拟化需要你自己先打开。"
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecMain} $(DESC_Main)
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} $(DESC_Desktop)
  !insertmacro MUI_DESCRIPTION_TEXT ${SecWsl} $(DESC_Wsl)
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Section "Uninstall"
  SetRegView 64
  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\kernel"
  RMDir /r "$INSTDIR\scrcpy"
  RMDir /r "$INSTDIR\images"
  Delete "$INSTDIR\AndroidMulti.exe"
  Delete "$INSTDIR\amctl.exe"
  Delete "$INSTDIR\icon.ico"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\THIRD_PARTY.txt"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$DESKTOP\${APPNAME_CN}.lnk"
  RMDir /r "$SMPROGRAMS\${APPNAME_CN}"
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\RunOnce" "${APPNAME}Setup"
  DeleteRegKey HKLM "${UNINST_KEY}"
  DeleteRegKey HKLM "Software\${APPNAME}"
  MessageBox MB_ICONINFORMATION "程序已卸载。$\r$\n$\r$\nWSL、Ubuntu、Docker 和里面的安卓实例没有动。$\r$\n换过的内核在 C:\wsl-kernel，用户目录下的 .wslconfig 里有一行 kernel=，想换回微软默认内核时删掉这一行再运行 wsl --shutdown。"
SectionEnd
