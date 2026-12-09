# SJ業務ポータル：アンインストール（このパソコンをサーバーとして使うのをやめ、セットアップで変えた設定を元に戻す）
# 「C:\SJPortal\アンインストール（元に戻す）.bat」から起動します。
# データ（C:\SJPortal\data）は、残す・デスクトップにコピーしてから消す・消す、から選べます。
param(
    [string]$Root = "C:\SJPortal",
    [ValidateSet("", "keep", "copy", "delete")][string]$DataChoice = "",  # 動作確認用：聞かずにデータの扱いを決める
    [switch]$Yes,          # 動作確認用：最初の確認を省く
    [switch]$SkipSystem,   # 動作確認用：Windows の設定（タスク・ファイアウォール・電源・デスクトップ）に触らない
    [switch]$RespectExecutionPolicy,
    [switch]$NoPause
)
. "$PSScriptRoot\common.ps1"
$ErrorActionPreference = "Continue"
$Host.UI.RawUI.WindowTitle = "SJ業務ポータル　アンインストール"

if (-not $SkipSystem -and -not (Assert-Admin)) {
    Write-Note "管理者の権限が必要です。「このアプリがデバイスに変更を加えることを許可しますか？」と出たら「はい」を押してください。"
    Start-PortalElevated $PSCommandPath "" -RespectExecutionPolicy:$RespectExecutionPolicy
    exit
}
Disable-ClickPause

Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "  SJ業務ポータル　アンインストール（元に戻す）" -ForegroundColor Cyan
Write-Host "==============================================" -ForegroundColor Cyan
Write-Note "このパソコンをポータルのサーバーとして使うのをやめ、セットアップで変えた Windows の設定を元に戻します。"
Write-Note "この作業のあとは、誰もこのパソコンのポータルを開けなくなります。"
if (-not $Yes) {
    $answer = Read-Host "続けてよければ「はい」と入力して Enter（やめる場合は何も入力せずに Enter）"
    if ($answer -ne "はい") { Write-Note "やめました。何も変わっていません。"; if (-not $NoPause) { Pause-End }; exit 0 }
}

# ---- データをどうするか ----
if (-not $DataChoice) {
    Write-Step "データ（アカウント・日報・シフトなど）をどうしますか？"
    Write-Host "  1. このパソコンに残す（あとで同じパソコンにセットアップし直すと、続きから使えます）【おすすめ】"
    Write-Host "  2. デスクトップにコピーしてから、このパソコンのデータを消す（別のパソコンに移すときなど）"
    Write-Host "  3. 完全に消す（元に戻せません）"
    $pick = Read-Host "番号を入力して Enter（何も入力しなければ 1）"
    $DataChoice = switch ($pick) { "2" { "copy" } "3" { "delete" } default { "keep" } }
    if ($DataChoice -eq "delete") {
        $sure = Read-Host "データは元に戻せません。本当に消す場合は「削除」と入力して Enter"
        if ($sure -ne "削除") { $DataChoice = "keep"; Write-Note "データは残します。" }
    }
}

# ---- 1. 止める・最後のバックアップ ----
Write-Step "1/6　ポータルを止めて、最後のバックアップを取っています"
if ($SkipSystem) { Stop-Portal -KeepTask } else { Stop-Portal }
if ((Test-Path $Py) -and (Test-Path (Join-Path $Data "portal.sqlite3"))) {
    & $Py (Join-Path $PSScriptRoot "backup_db.py") $Data 2>&1 | ForEach-Object { Write-Note "$_" }
}

# ---- 2. 自動起動・定期処理 ----
Write-Step "2/6　自動起動・期限処理・バックアップの予定を消しています"
if (-not $SkipSystem) {
    foreach ($task in $TaskNames) {
        if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $task -Confirm:$false
            Write-Ok "消しました：$task"
        }
    }
} else { Write-Note "（動作確認のため省略）" }

# ---- 3. ファイアウォール ----
Write-Step "3/6　ファイアウォールの入口（$Port）を閉じています"
if (-not $SkipSystem) {
    Get-NetFirewallRule -DisplayName $FirewallRuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Write-Ok "ほかのパソコンからこのパソコンの入口 $Port につながらないようにしました。"
} else { Write-Note "（動作確認のため省略）" }

# ---- 4. 電源 ----
Write-Step "4/6　電源の設定を元に戻しています"
if (-not $SkipSystem) {
    $before = $null
    if (Test-Path $PowerBackupFile) { $before = Get-Content $PowerBackupFile -Raw -Encoding UTF8 | ConvertFrom-Json }
    # 別のパソコンから移してきたデータの記録なら使わない
    if ($before -and $before.computer -and $before.computer -ne $env:COMPUTERNAME) { $before = $null }
    if ($before) {
        if ($null -ne $before.standby_seconds) { powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP STANDBYIDLE $before.standby_seconds | Out-Null }
        if ($null -ne $before.hibernate_seconds) { powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP HIBERNATEIDLE $before.hibernate_seconds | Out-Null }
        if ($null -ne $before.lid_action) { powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION $before.lid_action | Out-Null }
        Write-Ok "セットアップの前の設定（$($before.saved_at) に記録）に戻しました。"
    } else {
        # 記録がない場合は Windows の標準的な値にする（スリープ30分、ふたを閉じたらスリープ）
        powercfg /change standby-timeout-ac 30 | Out-Null
        powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 1 | Out-Null
        Write-Ok "Windows の標準的な設定（電源につないでいても30分でスリープ、ふたを閉じたらスリープ）にしました。"
    }
    powercfg /setactive SCHEME_CURRENT | Out-Null
} else { Write-Note "（動作確認のため省略）" }

# ---- 5. デスクトップと管理用ファイル ----
Write-Step "5/6　デスクトップのアイコンと、プログラムを消しています"
if (-not $SkipSystem) {
    $desktop = [Environment]::GetFolderPath("CommonDesktopDirectory")
    foreach ($name in $ShortcutNames) { Remove-Item (Join-Path $desktop $name) -ErrorAction SilentlyContinue }
    Write-Ok "デスクトップのアイコンを消しました。"
}
Get-ChildItem $Root -Filter "*.bat" -ErrorAction SilentlyContinue | Remove-Item -ErrorAction SilentlyContinue
# 更新のときの控え（app-previous）と作業フォルダ（update-work）も消す
foreach ($folder in @($Venv, $App, (Join-Path $Root "app-previous"), (Join-Path $Root "update-work"))) {
    if (Test-Path $folder) { Remove-Item -Recurse -Force $folder -ErrorAction SilentlyContinue }
}
Write-Ok "プログラム（$App）と Python の実行環境（$Venv）を消しました。"

# ---- 6. データ ----
Write-Step "6/6　データ"
switch ($DataChoice) {
    "keep" {
        Write-Ok "データは $Data に残しています。"
        Write-Note "同じパソコンで「セットアップ・更新.bat」を実行し直すと、このデータで続きから使えます。"
        Write-Note "不要になったら、$Root フォルダごと削除してかまいません。"
    }
    "copy" {
        $dest = Join-Path ([Environment]::GetFolderPath("Desktop")) ("SJPortalのデータ_" + (Get-Date -Format "yyyyMMdd-HHmm"))
        robocopy $Data $dest /E /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -lt 8 -and (Test-Path (Join-Path $dest "portal.sqlite3"))) {
            Remove-Item -Recurse -Force $Root -ErrorAction SilentlyContinue
            Write-Ok "データをデスクトップの「$(Split-Path $dest -Leaf)」にコピーし、このパソコンのデータを消しました。"
            Write-Warn "コピーしたフォルダには学生の情報と秘密鍵が入っています。USBメモリなどで移したら、デスクトップからは消してください。"
        } else {
            Write-Warn "コピーを確認できなかったため、データは消さずに $Data に残しました。"
        }
    }
    "delete" {
        Remove-Item -Recurse -Force $Root -ErrorAction SilentlyContinue
        Write-Ok "データを含めて、$Root を完全に消しました。"
    }
}

Write-Host ""
Write-Host "==============================================" -ForegroundColor Green
Write-Host "  アンインストールが終わりました" -ForegroundColor Green
Write-Host "==============================================" -ForegroundColor Green
Write-Note "Python 本体は残っています。不要なら「設定」→「アプリ」から「Python」をアンインストールしてください。"
Write-Note "Windows のログインのパスワードはそのままです（安全のため、そのままをおすすめします）。"
if (-not $NoPause) { Pause-End }
