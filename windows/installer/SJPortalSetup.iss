; SJ業務ポータルのインストーラー（Inno Setup 6）
; windows\installer\build.py から作る（GitHub Actions が新しい版のたびに自動で作り、リリースに付ける）。
; Python の公式インストーラーを同梱し、Python が入っていないパソコンには先に入れる。
#ifndef PortalVersion
  #define PortalVersion "0.0"
#endif

[Setup]
AppName=SJ業務ポータル
AppVersion={#PortalVersion}
AppVerName=SJ業務ポータル {#PortalVersion}
CreateAppDir=no
PrivilegesRequired=admin
Uninstallable=no
DisableWelcomePage=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
OutputDir=build
OutputBaseFilename=SJPortalSetup

[Languages]
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"

[Messages]
WelcomeLabel1=SJ業務ポータル {#PortalVersion} のセットアップ
WelcomeLabel2=このパソコンに SJ業務ポータルを入れます。すでに入っている場合は、新しい版に更新します（データは消えません）。%n%nPython などの必要なものも、このインストーラーがまとめて入れます。%n%n途中で黒い画面が開き、問い合わせ先と、最初の職員アカウントを聞かれます。画面の案内に従ってください。
ReadyLabel1=準備ができました。
ReadyLabel2a=「インストール」を押すと始まります。終わるまで5〜10分ほどかかります。

[Files]
Source: "payload\*"; DestDir: "{tmp}\SJPortal"; Flags: ignoreversion recursesubdirs createallsubdirs deleteafterinstall
#ifdef BundledPython
Source: "python\python-setup.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall
#endif

[Code]
var
  PortalSetupFailed: Boolean;

{ 自動のテスト（GitHub Actions）では /PORTALTEST=1 を付けて、入力を求めずに最後まで進める }
function IsTestRun: Boolean;
begin
  Result := ExpandConstant('{param:PORTALTEST|0}') = '1';
end;

#ifdef BundledPython
function HasPythonVersion(Version: String): Boolean;
begin
  Result := RegKeyExists(HKLM, 'SOFTWARE\Python\PythonCore\' + Version + '\InstallPath')
    or RegKeyExists(HKCU, 'Software\Python\PythonCore\' + Version + '\InstallPath');
end;

function HasPython: Boolean;
begin
  Result := HasPythonVersion('3.14') or HasPythonVersion('3.13') or HasPythonVersion('3.12');
end;

procedure InstallPython;
var
  ResultCode: Integer;
begin
  { 自動のテストでは、もともと入っている Python があっても同梱の Python を入れて、その流れを確かめる }
  if HasPython and not IsTestRun then
    exit;
  WizardForm.StatusLabel.Caption := 'Python を入れています（数分かかることがあります）…';
  if not Exec(ExpandConstant('{tmp}\python-setup.exe'),
    '/quiet InstallAllUsers=1 PrependPath=0 Shortcuts=0 AssociateFiles=0 Include_doc=0 Include_test=0 Include_tcltk=0 Include_dev=0 Include_launcher=1 InstallLauncherAllUsers=1',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode) or ((ResultCode <> 0) and (ResultCode <> 3010)) then
  begin
    PortalSetupFailed := True;
    RaiseException('Python を入れられませんでした（コード ' + IntToStr(ResultCode) + '）。パソコンを再起動してから、もう一度このインストーラーを実行してください。');
  end;
end;
#endif

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  Parameters: String;
begin
  if CurStep <> ssPostInstall then
    exit;

#ifdef BundledPython
  InstallPython;
#endif

#ifdef Signed
  { 署名した版：パソコンの実行ポリシーに従う }
  Parameters := '-NoProfile -File ' + AddQuotes(ExpandConstant('{tmp}\SJPortal\windows\setup.ps1')) + ' -RespectExecutionPolicy';
#else
  { 署名していない版：「セットアップ・更新.bat」と同じく、この実行のときだけ実行ポリシーを緩める }
  Parameters := '-NoProfile -ExecutionPolicy Bypass -File ' + AddQuotes(ExpandConstant('{tmp}\SJPortal\windows\setup.ps1'));
#endif
  if IsTestRun then
    Parameters := Parameters + ' -NoPause -SkipStaff';

  WizardForm.StatusLabel.Caption := 'SJ業務ポータルを設定しています。開いた黒い画面の案内に従ってください…';
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), Parameters,
    ExpandConstant('{tmp}\SJPortal'), SW_SHOWNORMAL, ewWaitUntilTerminated, ResultCode) then
  begin
    PortalSetupFailed := True;
    RaiseException('セットアップを開始できませんでした。Windowsの実行ポリシーとセットアップログを確認してください。');
  end;
  if ResultCode <> 0 then
  begin
    PortalSetupFailed := True;
    RaiseException('セットアップが途中で止まりました。C:\SJPortal\data\logs のログを確認してください。');
  end;
end;

function GetCustomSetupExitCode: Integer;
begin
  if PortalSetupFailed then
    Result := 1
  else
    Result := 0;
end;
