; AutoGMX NSIS installer (Unicode, MUI2) — an alternative to installer.iss.
; Compile with:  makensis /DAPP_VERSION=0.6.10 packaging\installer.nsi
; build-offline-installer.ps1 / build-online-installer.ps1 pass the payload dir.
;
; Installs into Program Files, keeps user data in %LOCALAPPDATA%/%APPDATA%, and
; the uninstaller NEVER removes user projects (they live outside $INSTDIR/AppData).

Unicode true

!include "MUI2.nsh"

!ifndef APP_VERSION
!define APP_VERSION "0.6.10"
!endif
!define APP_NAME "AutoGMX"
!define APP_PUBLISHER "AutoGMX Project"
!define APP_EXE "AutoGMX.exe"
!define CLI_EXE "autogmx-cli.exe"
!ifndef PAYLOAD_DIR
  !define PAYLOAD_DIR "..\dist\AutoGMX"
!endif
!ifndef OUT_FILE
  !define OUT_FILE "..\dist\AutoGMX-Setup-x64.exe"
!endif
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\AutoGMX"

Name "${APP_NAME} ${APP_VERSION}"
OutFile "${OUT_FILE}"
InstallDir "$PROGRAMFILES64\${APP_NAME}"
InstallDirRegKey HKLM "Software\${APP_NAME}" "InstallDir"
RequestExecutionLevel admin
SetCompressor /SOLID lzma
VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey "ProductName" "${APP_NAME}"
VIAddVersionKey "FileVersion" "${APP_VERSION}"
VIAddVersionKey "CompanyName" "${APP_PUBLISHER}"

!define MUI_ABORTWARNING
!define MUI_ICON "..\app\resources\autogmx.ico"
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "English"

InstType "$(TYPE_TYPICAL)"
InstType "$(TYPE_FULL)"

; ---- localized strings -----------------------------------------------------
LangString TYPE_TYPICAL ${LANG_SIMPCHINESE} "典型安装"
LangString TYPE_TYPICAL ${LANG_ENGLISH} "Typical"
LangString TYPE_FULL ${LANG_SIMPCHINESE} "完整安装"
LangString TYPE_FULL ${LANG_ENGLISH} "Full"
LangString SEC_MAIN ${LANG_SIMPCHINESE} "AutoGMX 主程序与分析模块（必需）"
LangString SEC_MAIN ${LANG_ENGLISH} "AutoGMX core + analysis module (required)"
LangString SEC_DESKTOP ${LANG_SIMPCHINESE} "创建桌面快捷方式"
LangString SEC_DESKTOP ${LANG_ENGLISH} "Create a desktop shortcut"
LangString SEC_ASSOC ${LANG_SIMPCHINESE} "关联 .autogmx 项目文件"
LangString SEC_ASSOC ${LANG_ENGLISH} "Associate .autogmx project files"
LangString MSG_KEEP_PROJECTS ${LANG_SIMPCHINESE} "您的 AutoGMX 分子动力学项目和模拟结果不会被删除。"
LangString MSG_KEEP_PROJECTS ${LANG_ENGLISH} "Your AutoGMX projects and simulation results will NOT be removed."
LangString MSG_REMOVE_CACHE ${LANG_SIMPCHINESE} "是否删除 AutoGMX 的缓存和日志？（项目和设置会保留）"
LangString MSG_REMOVE_CACHE ${LANG_ENGLISH} "Remove AutoGMX cache and logs? (projects and settings are kept)"

; ---- install sections ------------------------------------------------------
Section "!$(SEC_MAIN)" SecMain
  SectionIn RO
  SetOutPath "$INSTDIR"
  File /r "${PAYLOAD_DIR}\*.*"
  CreateDirectory "$SMPROGRAMS\${APP_NAME}"
  CreateShortcut "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}"
  CreateShortcut "$SMPROGRAMS\${APP_NAME}\${APP_NAME} CLI.lnk" "$INSTDIR\${CLI_EXE}"
  CreateShortcut "$SMPROGRAMS\${APP_NAME}\Uninstall.lnk" "$INSTDIR\uninstall.exe"
  WriteRegStr HKLM "Software\${APP_NAME}" "InstallDir" "$INSTDIR"
  WriteRegStr HKLM "Software\${APP_NAME}" "Version" "${APP_VERSION}"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayName" "${APP_NAME}"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKLM "${UNINST_KEY}" "Publisher" "${APP_PUBLISHER}"
  WriteRegStr HKLM "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\${APP_EXE}"
  WriteRegStr HKLM "${UNINST_KEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegDWORD HKLM "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINST_KEY}" "NoRepair" 1
  WriteUninstaller "$INSTDIR\uninstall.exe"
SectionEnd

Section "$(SEC_DESKTOP)" SecDesktop
  SectionIn 1 2
  CreateShortcut "$DESKTOP\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}"
SectionEnd

Section "$(SEC_ASSOC)" SecAssoc
  SectionIn 1 2
  WriteRegStr HKCR ".autogmx" "" "AutoGMX.Project"
  WriteRegStr HKCR "AutoGMX.Project" "" "AutoGMX Molecular Dynamics Project"
  WriteRegStr HKCR "AutoGMX.Project\DefaultIcon" "" "$INSTDIR\${APP_EXE},0"
  WriteRegStr HKCR "AutoGMX.Project\shell\open\command" "" '"$INSTDIR\${APP_EXE}" "%1"'
SectionEnd

; ---- uninstall -------------------------------------------------------------
Section "Uninstall"
  MessageBox MB_OK "$(MSG_KEEP_PROJECTS)"
  Delete "$DESKTOP\${APP_NAME}.lnk"
  RMDir /r "$SMPROGRAMS\${APP_NAME}"
  DeleteRegKey HKCR ".autogmx"
  DeleteRegKey HKCR "AutoGMX.Project"
  DeleteRegKey HKLM "${UNINST_KEY}"
  DeleteRegKey HKLM "Software\${APP_NAME}"
  RMDir /r "$INSTDIR"
  ; User data (%APPDATA%\AutoGMX config) is preserved. Cache/logs are optional.
  MessageBox MB_YESNO "$(MSG_REMOVE_CACHE)" IDNO skip_cache
  RMDir /r "$LOCALAPPDATA\AutoGMX"
  skip_cache:
SectionEnd
