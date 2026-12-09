# SJ業務ポータル：サーバーを動かす（タスクスケジューラから自動で起動される。直接実行してもよい）
param([string]$Root = "C:\SJPortal")
. "$PSScriptRoot\common.ps1"
# サーバーは通常の案内も「エラー出力」に書くため、止まらないようにする
$ErrorActionPreference = "Continue"
New-Item -ItemType Directory -Force $Logs | Out-Null
$events = Join-Path $Logs "server-start-stop.log"
Add-Content -Path $events -Encoding UTF8 -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') 起動"
# 学内ネットワークのどのアドレスからでも受け付ける（Windows のファイアウォールで入口 8000 を許可している）
$process = Start-Process -FilePath $Py -WorkingDirectory $App -NoNewWindow -Wait -PassThru `
    -ArgumentList @("-m", "waitress", "--listen=*:$Port", "--threads=8", "--ident=SJ-Portal", "config.wsgi:application") `
    -RedirectStandardError (Join-Path $Logs "server.log") -RedirectStandardOutput (Join-Path $Logs "server-output.log")
Add-Content -Path $events -Encoding UTF8 -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') 停止（終了コード $($process.ExitCode)）"
exit $process.ExitCode
