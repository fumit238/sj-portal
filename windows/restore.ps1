# SJ業務ポータル：バックアップから戻す
param([string]$Root = "C:\SJPortal", [switch]$Pause, [int]$Choice = 0, [switch]$SkipSystem, [switch]$RespectExecutionPolicy)
. "$PSScriptRoot\common.ps1"
if (-not $SkipSystem -and -not (Assert-Admin)) {
    Start-PortalElevated $PSCommandPath " -Pause" -RespectExecutionPolicy:$RespectExecutionPolicy
    exit
}
$Host.UI.RawUI.WindowTitle = "SJ業務ポータル　バックアップから戻す"
$list = @(Get-ChildItem $Backups -Filter "portal-*.sqlite3" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 15)
if ($list.Count -eq 0) { Write-Warn "バックアップがありません。"; if ($Pause) { Pause-End }; exit 1 }

Write-Step "どの時点に戻しますか？（戻すと、その時点より後に入力された内容は消えます）"
for ($i = 0; $i -lt $list.Count; $i++) {
    Write-Host ("  {0,2}. {1}" -f ($i + 1), $list[$i].LastWriteTime.ToString("yyyy年M月d日 H:mm"))
}
if ($Choice -lt 1) {
    $answer = Read-Host "番号を入力して Enter（やめる場合は何も入力せずに Enter）"
    if (-not $answer) { Write-Note "やめました。"; if ($Pause) { Pause-End }; exit 0 }
    $Choice = [int]$answer
    $confirm = Read-Host "$($list[$Choice - 1].LastWriteTime.ToString('yyyy年M月d日 H:mm')) の状態に戻します。よろしければ「はい」と入力して Enter"
    if ($confirm -ne "はい") { Write-Note "やめました。"; if ($Pause) { Pause-End }; exit 0 }
}
$chosen = $list[$Choice - 1]
$db = Join-Path $Data "portal.sqlite3"

Write-Step "ポータルを止めています"
if ($SkipSystem) { Stop-Portal -KeepTask } else { Stop-Portal }
Write-Step "戻しています"
if (Test-Path $db) {
    $keep = Join-Path $Backups ("before-restore-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".sqlite3")
    Copy-Item $db $keep
    Write-Ok "戻す前のデータも念のため保存しました：$keep"
}
Remove-Item "$db-wal", "$db-shm" -ErrorAction SilentlyContinue
Copy-Item $chosen.FullName $db -Force
Write-Ok "$($chosen.LastWriteTime.ToString('yyyy年M月d日 H:mm')) の状態に戻しました。"
if (-not $SkipSystem) {
    Start-ScheduledTask -TaskName "$($TaskPrefix)_サーバー"
    if (Wait-PortalRunning 60) { Write-Ok "ポータルを起動しました。" } else { Write-Warn "起動を確認できませんでした。パソコンを再起動してください。" }
}
if ($Pause) { Pause-End }
