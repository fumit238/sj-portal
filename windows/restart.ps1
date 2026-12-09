# SJ業務ポータル：再起動（止まっている・動きがおかしいとき）
param([string]$Root = "C:\SJPortal", [switch]$Pause, [switch]$RespectExecutionPolicy)
. "$PSScriptRoot\common.ps1"
if (-not (Assert-Admin)) {
    Start-PortalElevated $PSCommandPath " -Pause" -RespectExecutionPolicy:$RespectExecutionPolicy
    exit
}
Write-Step "ポータルを止めています"
Stop-Portal
Write-Step "ポータルを起動しています"
# 「ポータルを止める」で止めていた場合も、自動起動・期限処理・バックアップを元どおり有効にする
foreach ($task in $TaskNames) { Enable-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue | Out-Null }
Start-ScheduledTask -TaskName "$($TaskPrefix)_サーバー"
if (Wait-PortalRunning 60) { Write-Ok "起動しました。" }
else { Write-Warn "起動を確認できませんでした。パソコンを再起動してください。直らない場合は、$Logs の server.log を開発担当者に送ってください。" }
if ($Pause) { Pause-End }
