; AutoGMX Windows installer (Inno Setup 6+)
; Build with:  build_installer.ps1  (passes /DAppVersion=<x.y.z>)
; or manually:  ISCC.exe /DAppVersion=0.6.10 packaging\installer.iss
;
; Design goals (see AutoGMX spec sections 2-4, 32):
;   * install program files into Program Files ({autopf}\AutoGMX);
;   * keep user data out of Program Files (logs/cache in %LOCALAPPDATA%\AutoGMX,
;     config in %APPDATA%\AutoGMX\config);
;   * support overwrite upgrade (stable AppId) while preserving settings;
;   * register .autogmx / .yaml / .yml file associations (optional task);
;   * uninstall removes the program only and NEVER deletes user MD projects.

#ifndef AppVersion
#define AppVersion "0.6.10"
#endif
#define AppName "AutoGMX"
#define AppPublisher "AutoGMX Project"
#define AppExe "AutoGMX.exe"
#define CliExe "autogmx-cli.exe"

[Setup]
; A stable AppId makes Windows treat re-installs as upgrades of the same product.
AppId={{7C4B9E2A-1D3F-4A5B-9C8D-AF0E12345678}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputBaseFilename=AutoGMX-Setup-x64
OutputDir=..\dist
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName} {#AppVersion}
SetupLogging=yes
; LicenseFile is optional; only shown if present at compile time.
#if FileExists("..\LICENSE")
LicenseFile=..\LICENSE
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
; To add Simplified Chinese, drop ChineseSimplified.isl into Inno's Languages
; folder and uncomment the next line:
; Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式 / Create a desktop shortcut"; GroupDescription: "快捷方式:"; Flags: unchecked
Name: "associate"; Description: "关联 .autogmx 项目文件 / Associate .autogmx project files"; GroupDescription: "文件关联:"

[Files]
; The PyInstaller one-folder output. build_windows.ps1 produces dist\AutoGMX\.
Source: "..\dist\AutoGMX\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\{#AppName} 命令行"; Filename: "{app}\{#CliExe}"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
; ProgID for AutoGMX project files.
Root: HKA; Subkey: "Software\Classes\AutoGMX.Project"; ValueType: string; ValueName: ""; ValueData: "AutoGMX 分子动力学项目"; Flags: uninsdeletekey; Tasks: associate
Root: HKA; Subkey: "Software\Classes\AutoGMX.Project\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#AppExe},0"; Tasks: associate
Root: HKA; Subkey: "Software\Classes\AutoGMX.Project\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: associate
; .autogmx -> AutoGMX.Project
Root: HKA; Subkey: "Software\Classes\.autogmx"; ValueType: string; ValueName: ""; ValueData: "AutoGMX.Project"; Flags: uninsdeletevalue; Tasks: associate
; .yaml / .yml -> AutoGMX config (open with AutoGMX; does not steal the default verb)
Root: HKA; Subkey: "Software\Classes\.autogmx\OpenWithProgids"; ValueType: string; ValueName: "AutoGMX.Project"; ValueData: ""; Flags: uninsdeletevalue; Tasks: associate

[Run]
Filename: "{app}\{#AppExe}"; Description: "启动 {#AppName} / Launch {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Remove only program files that the installer created.
Type: filesandordirs; Name: "{app}"

[Code]
{ Uninstall must never delete user MD projects (they live outside {app} and
  outside AppData). Configuration is preserved by default; the user may opt to
  remove cache/logs, and separately the config, via two prompts (replacing the
  spec's checkboxes with equivalent yes/no choices). }
procedure CurUninstallStepChanged(CurStep: TUninstallStep);
var
  LocalData, ConfigDir: String;
begin
  if CurStep = usUninstall then
  begin
    MsgBox('您的 AutoGMX 分子动力学项目和模拟结果不会被删除。' + #13#10 +
           'Your AutoGMX projects and simulation results will NOT be removed.',
           mbInformation, MB_OK);
  end
  else if CurStep = usPostUninstall then
  begin
    LocalData := ExpandConstant('{localappdata}\AutoGMX');
    ConfigDir := ExpandConstant('{userappdata}\AutoGMX');
    if DirExists(LocalData) then
      if MsgBox('是否删除 AutoGMX 的缓存和日志？(项目和设置会保留)' + #13#10 +
                'Remove AutoGMX cache and logs? (projects and settings are kept)',
                mbConfirmation, MB_YESNO) = IDYES then
        DelTree(LocalData, True, True, True);
    if DirExists(ConfigDir) then
      if MsgBox('是否同时删除 AutoGMX 的用户配置？' + #13#10 +
                'Also remove AutoGMX user configuration?',
                mbConfirmation, MB_YESNO) = IDYES then
        DelTree(ConfigDir, True, True, True);
  end;
end;
