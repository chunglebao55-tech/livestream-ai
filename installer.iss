; Bộ cài Windows cho LiveMate (Inno Setup 6)
; Build: chạy "python build.py" trước, rồi: ISCC installer.iss
; Kết quả: installer_output\LiveMate-Setup-<version>.exe

#define AppName "LiveMate"
#ifndef AppVersion
  ; release.py truyền vào: ISCC /DAppVersion=1.2.3 installer.iss
  #define AppVersion "1.0.0"
#endif
#define AppExe "LiveMate.exe"
#define OldExe "LivestreamAI.exe"

[Setup]
AppId={{C14392C2-8D51-4D03-8464-09A72013E9B2}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppName}
DefaultDirName={autopf}\LiveMate
; đổi tên thư mục cài: không dùng lại thư mục cũ (LivestreamAI), bản cũ được xóa sau khi cài
UsePreviousAppDir=no
DefaultGroupName={#AppName}
; đổi tên app: không dùng lại thư mục Start Menu cũ
UsePreviousGroup=no
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=installer_output
OutputBaseFilename=LiveMate-Setup-{#AppVersion}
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
; lối tắt mang tên cũ (trước khi đổi tên thành LiveMate)
Type: files; Name: "{autodesktop}\Livestream AI.lnk"
Type: filesandordirs; Name: "{autoprograms}\Livestream AI"

[Files]
Source: "dist\LiveMate\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Gỡ cài đặt {#AppName}"; Filename: "{uninstallexe}"
; Check thay cho Tasks: cập nhật ngầm vẫn trỏ lại lối tắt Desktop đã có sang exe mới
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Check: WantDesktopIcon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Mở {#AppName}"; Flags: nowait postinstall skipifsilent
; Cập nhật từ trong app (chạy ngầm): cài xong tự mở lại app
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: ShouldRelaunch

[Code]
var
  OldDir: String;
  HadDesktop: Boolean;

{ Cài ngầm (cập nhật từ trong app) thì mở lại app, trừ khi chạy với /NOLAUNCH }
function ShouldRelaunch: Boolean;
begin
  Result := WizardSilent and (Pos('/NOLAUNCH', Uppercase(GetCmdTail)) = 0);
end;

function WantDesktopIcon: Boolean;
begin
  Result := WizardIsTaskSelected('desktopicon') or HadDesktop;
end;

{ Thư mục cài của bản trước (có thể là tên cũ LivestreamAI) }
function PrevAppDir: String;
var
  Key: String;
begin
  Result := '';
  Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{C14392C2-8D51-4D03-8464-09A72013E9B2}_is1';
  if not RegQueryStringValue(HKCU, Key, 'Inno Setup: App Path', Result) then
    RegQueryStringValue(HKLM, Key, 'Inno Setup: App Path', Result);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  { đã có lối tắt Desktop (tên mới, hoặc tên cũ "Livestream AI" sắp bị xóa) thì tạo lại trỏ sang exe mới }
  HadDesktop := FileExists(ExpandConstant('{autodesktop}\{#AppName}.lnk')) or
                FileExists(ExpandConstant('{autodesktop}\Livestream AI.lnk'));
  OldDir := PrevAppDir;
  { app tên cũ chạy ở thư mục khác nên trình đóng app của Windows không thấy: tự tắt }
  if (OldDir <> '') and FileExists(AddBackslash(OldDir) + '{#OldExe}') then
  begin
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#OldExe}', '', SW_HIDE, ewWaitUntilTerminated, Code);
    Sleep(800);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  { xóa bản cài cũ (chỉ khi đúng là thư mục của app tên cũ) }
  if (CurStep = ssPostInstall) and (OldDir <> '') and
     (CompareText(RemoveBackslash(OldDir), RemoveBackslash(ExpandConstant('{app}'))) <> 0) and
     FileExists(AddBackslash(OldDir) + '{#OldExe}') then
    DelTree(OldDir, True, True, True);
end;
