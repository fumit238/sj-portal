[Setup]
AppName=SJ業務ポータル
AppVersion={#PortalVersion}
CreateAppDir=no
PrivilegesRequired=admin
Uninstallable=no
DisableWelcomePage=no
OutputDir=build
OutputBaseFilename=SJPortalSetup

[Files]
Source: "payload\*"; DestDir: "{tmp}\SJPortal"; Flags: ignoreversion recursesubdirs createallsubdirs deleteafterinstall

[Code]
var
  PortalSetupFailed: Boolean;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  Parameters: String;
begin
  if CurStep <> ssPostInstall then
    exit;

  Parameters := '-NoProfile -File ' + AddQuotes(ExpandConstant('{tmp}\SJPortal\windows\setup.ps1')) + ' -RespectExecutionPolicy';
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
