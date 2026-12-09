# SJ業務ポータル：今すぐバックアップ（毎日12時にも自動で実行される）
param([string]$Root = "C:\SJPortal", [switch]$Pause)
. "$PSScriptRoot\common.ps1"
$ErrorActionPreference = "Continue"
New-Item -ItemType Directory -Force $Logs | Out-Null
Write-Step "バックアップしています"
$output = & $Py (Join-Path $PSScriptRoot "backup_db.py") $Data 2>&1
$output | ForEach-Object { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $_" } | Add-Content -Path (Join-Path $Logs "backup.log") -Encoding UTF8
$output | ForEach-Object { Write-Host "  $_" }
if ($Pause) { Pause-End }
