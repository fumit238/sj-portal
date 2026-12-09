# SJ業務ポータル：業務依頼の期限処理（タスクスケジューラから1時間ごとに自動で実行される）
param([string]$Root = "C:\SJPortal")
. "$PSScriptRoot\common.ps1"
$ErrorActionPreference = "Continue"
New-Item -ItemType Directory -Force $Logs | Out-Null
Push-Location $App
$output = & $Py manage.py send_work_deadline_notices 2>&1
Pop-Location
$output | ForEach-Object { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $_" } | Add-Content -Path (Join-Path $Logs "deadline.log") -Encoding UTF8
# ついでに、ポータルの新しい版が出ていないか確かめる（6時間に1回だけ GitHub に問い合わせる）
Push-Location $App
$output = & $Py manage.py portal_update check 2>&1
Pop-Location
$output | ForEach-Object { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $_" } | Add-Content -Path (Join-Path $Logs "update-check.log") -Encoding UTF8
