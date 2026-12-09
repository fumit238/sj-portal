# SJ業務ポータル：ポータルを止める（別のパソコンへデータを移す前など）
# 止めたあとは「ポータルを再起動.bat」かパソコンの再起動で、また動き出します。
param([string]$Root = "C:\SJPortal", [switch]$Pause, [switch]$SkipSystem, [switch]$RespectExecutionPolicy)
. "$PSScriptRoot\common.ps1"
if (-not $SkipSystem -and -not (Assert-Admin)) {
    Start-PortalElevated $PSCommandPath " -Pause" -RespectExecutionPolicy:$RespectExecutionPolicy
    exit
}
Write-Step "ポータルを止めています"
if (-not $SkipSystem) {
    # 期限処理・バックアップも含めて止め、パソコンを再起動しても動き出さないようにする（データを移す途中で動かないように）
    foreach ($task in $TaskNames) { Disable-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue | Out-Null }
}
if ($SkipSystem) { Stop-Portal -KeepTask } else { Stop-Portal }
if (Test-PortalRunning) { Write-Warn "止められませんでした。パソコンを再起動してから、もう一度実行してください。" }
else {
    Write-Ok "止めました。今は誰もポータルを開けません（パソコンを再起動しても、止まったままです）。"
    Write-Note "また動かすときは「ポータルを再起動.bat」を実行してください。"
}
if ($Pause) { Pause-End }
