; Bộ cài Windows cho Livestream AI (Inno Setup 6)
; Build: chạy "python build.py" trước, rồi: ISCC installer.iss
; Kết quả: installer_output\LivestreamAI-Setup-<version>.exe

#define AppName "Livestream AI"
#ifndef AppVersion
  ; release.py truyền vào: ISCC /DAppVersion=1.2.3 installer.iss
  #define AppVersion "1.0.0"
#endif
#define AppExe "LivestreamAI.exe"

[Setup]
AppId={{C14392C2-8D51-4D03-8464-09A72013E9B2}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppName}
DefaultDirName={autopf}\LivestreamAI
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=installer_output
OutputBaseFilename=LivestreamAI-Setup-{#AppVersion}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
; Khi cập nhật từ trong app: tự đóng app đang chạy
CloseApplications=force
RestartApplications=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Tạo biểu tượng ngoài Desktop"; Flags: checkedonce

[InstallDelete]
; Xóa thư viện của bản cũ để không lẫn file khi cập nhật
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\LivestreamAI\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Gỡ cài đặt {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Mở {#AppName}"; Flags: nowait postinstall skipifsilent
; Cập nhật từ trong app (chạy ngầm): cài xong tự mở lại app
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: ShouldRelaunch

[Code]
{ Cài ngầm (cập nhật từ trong app) thì mở lại app, trừ khi chạy với /NOLAUNCH }
function ShouldRelaunch: Boolean;
begin
  Result := WizardSilent and (Pos('/NOLAUNCH', Uppercase(GetCmdTail)) = 0);
end;
