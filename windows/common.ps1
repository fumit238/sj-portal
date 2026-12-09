# SJ業務ポータル：各スクリプトで共通に使う設定（直接は実行しない）
# フォルダ構成
#   C:\SJPortal\app   … プログラム（新しい版に入れ替える）
#   C:\SJPortal\data  … データ（データベース・設定・バックアップ・記録）。入れ替えない
#   C:\SJPortal\venv  … Python の実行環境

$ErrorActionPreference = "Stop"
if (-not $Root) { $Root = "C:\SJPortal" }
$App = Join-Path $Root "app"
$Data = Join-Path $Root "data"
$Venv = Join-Path $Root "venv"
$Py = Join-Path $Venv "Scripts\python.exe"
$Backups = Join-Path $Data "backups"
$Logs = Join-Path $Data "logs"
$Port = 8000
$TaskPrefix = "SJ業務ポータル"
$env:PORTAL_DATA_DIR = $Data
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"

function Write-Step($text) { Write-Host ""; Write-Host "■ $text" -ForegroundColor Cyan }
function Write-Ok($text) { Write-Host "  ✓ $text" -ForegroundColor Green }
function Write-Note($text) { Write-Host "  $text" }
function Write-Warn($text) { Write-Host "  ！ $text" -ForegroundColor Yellow }

function Start-PortalElevated {
    param([string]$ScriptPath, [string]$Options, [switch]$RespectExecutionPolicy)
    $policyOption = if ($RespectExecutionPolicy) { "" } else { " -ExecutionPolicy Bypass" }
    $respectOption = if ($RespectExecutionPolicy) { " -RespectExecutionPolicy" } else { "" }
    Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile$policyOption -File `"$ScriptPath`"$Options$respectOption"
}

function Invoke-Manage {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)
    Push-Location $App
    try {
        & $Py manage.py @Arguments
        if ($LASTEXITCODE -ne 0) { throw "manage.py $($Arguments -join ' ') が失敗しました（終了コード $LASTEXITCODE）。" }
    } finally { Pop-Location }
}

function Get-PortalUrls {
    $ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" -and $_.AddressState -eq "Preferred" } |
        Sort-Object -Property InterfaceMetric |
        Select-Object -ExpandProperty IPAddress
    $urls = @($ips | ForEach-Object { "http://$($_):$Port/" })
    return [pscustomobject]@{ Urls = $urls; ByName = "http://$($env:COMPUTERNAME):$Port/" }
}

function Get-WifiNames {
    # つながっている Wi-Fi の名前。Wi-Fi がない・切れている・名前を読めない（位置情報の許可がない）ときは空
    $names = @()
    $lines = netsh wlan show interfaces 2>$null
    foreach ($line in $lines) {
        $parts = $line -split ":", 2
        if ($parts.Count -eq 2 -and $parts[0].Trim() -eq "SSID" -and $parts[1].Trim()) { $names += $parts[1].Trim() }
    }
    return $names | Select-Object -Unique
}

function Get-NetworkSummary {
    $up = @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq "Up" -and -not $_.Virtual })
    $wired = @($up | Where-Object { $_.PhysicalMediaType -eq "802.3" -or $_.MediaType -eq "802.3" })
    $wireless = @($up | Where-Object { $_.PhysicalMediaType -like "*802.11*" -or $_.MediaType -like "*802.11*" })
    return [pscustomobject]@{ Wired = $wired.Count -gt 0; Wireless = $wireless.Count -gt 0; WifiNames = @(Get-WifiNames) }
}

function Test-PortalRunning {
    try {
        $response = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/robots.txt" -UseBasicParsing -TimeoutSec 5
        return $response.StatusCode -eq 200
    } catch { return $false }
}

function Wait-PortalRunning([int]$Seconds = 60) {
    for ($i = 0; $i -lt $Seconds; $i++) {
        if (Test-PortalRunning) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Stop-Portal([switch]$KeepTask) {
    if (-not $KeepTask) { Stop-ScheduledTask -TaskName "$($TaskPrefix)_サーバー" -ErrorAction SilentlyContinue }
    # 仮想環境の python.exe は本体の Python を別に起動するため、入口 8000 を使っているものを止める
    Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique |
        ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
}

# このパソコン自身の記録なので、別のパソコンへ移す data フォルダの外に置く
$PowerBackupFile = Join-Path $Root "power-before.json"
$FirewallRuleName = "$TaskPrefix（受信 $Port）"
$TaskNames = @("$($TaskPrefix)_サーバー", "$($TaskPrefix)_期限処理", "$($TaskPrefix)_バックアップ", "$($TaskPrefix)_更新")
$ShortcutNames = @("SJ業務ポータル.url", "SJ業務ポータルのアドレス（掲示用）.url", "SJ業務ポータル（管理用フォルダ）.lnk")

function Get-PowerAc([string]$Sub, [string]$Setting) {
    # 電源につないでいるときの設定値（スリープまでの秒数など）。読めなければ $null
    $line = powercfg /query SCHEME_CURRENT $Sub $Setting 2>$null | Where-Object { $_ -match '\bAC\b' -and $_ -match '0x[0-9a-fA-F]+' } | Select-Object -First 1
    if ($line -match '(0x[0-9a-fA-F]+)\s*$') { return [Convert]::ToInt32($matches[1], 16) }
    return $null
}

function Save-PowerSettings {
    # セットアップで電源の設定を変える前に、元の値を記録しておく（アンインストールで元に戻すため）。最初の1回だけ
    if (Test-Path $PowerBackupFile) {
        $saved = Get-Content $PowerBackupFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if (-not $saved.computer -or $saved.computer -eq $env:COMPUTERNAME) { return }
        # 別のパソコンから移してきたデータの記録なので、このパソコンの値で記録し直す
    }
    $before = [ordered]@{
        standby_seconds = Get-PowerAc SUB_SLEEP STANDBYIDLE
        hibernate_seconds = Get-PowerAc SUB_SLEEP HIBERNATEIDLE
        lid_action = Get-PowerAc SUB_BUTTONS LIDACTION
        saved_at = (Get-Date -Format "yyyy-MM-dd HH:mm:ss")
        # データを別のパソコンに移したとき、前のパソコンの値で戻さないように、どのパソコンの記録かも残す
        computer = $env:COMPUTERNAME
    }
    [IO.File]::WriteAllText($PowerBackupFile, ($before | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
}

function Disable-ClickPause {
    # 黒い画面の中をクリックすると「選択」状態になり、Enter を押すまで処理が止まる（簡易編集モード）。
    # 以前は Windows の内部機能を直接呼んでこのモードを切っていたが、ウイルス対策ソフト（Windows Defender）に
    # 悪意のあるスクリプトと誤って判定され、ファイルが消されることがあったため、案内を出すだけにした。
    Write-Host "  ※ この黒い画面の中はクリックしないでください。クリックすると処理が止まります（止まったら Enter キーで再開します）。" -ForegroundColor Yellow
}

function Invoke-Native {
    # 外部のプログラムを動かし、出力を1行ずつ画面に出す（止まって見えないように）。終了コードを返す。
    param([string]$Exe, [string[]]$Arguments, [string]$Indent = "    ")
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Exe @Arguments 2>&1 | ForEach-Object { Write-Host "$Indent$_" }
        return $LASTEXITCODE
    } finally { $ErrorActionPreference = $previous }
}

function Assert-Admin {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Pause-End {
    Write-Host ""
    Read-Host "Enter キーを押すと、この画面を閉じます" | Out-Null
}
