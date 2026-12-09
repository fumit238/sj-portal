# SJ業務ポータル：新しい版への更新（画面の「ポータルの更新」から、タスク「SJ業務ポータル_更新」として起動される）
# 1. 更新の依頼（data\update\request.json）の版を GitHub からダウンロードし、SHA-256 を確かめる
# 2. ポータルを止め、元に戻すための控え（プログラムとデータベース）を取る
# 3. 新しい版の「セットアップ・更新」を、画面の入力なしで実行する
# 4. うまくいかなければ、控えから元の版とデータに戻して、ポータルを起動し直す
# 進み具合は data\update\progress.json に書き、画面がそれを読んで表示する。
param(
    [string]$Root = "C:\SJPortal",
    [string]$PackagePath,  # 動作確認用：ダウンロードの代わりにこの ZIP を使う
    [switch]$SkipSystem,   # 動作確認用：Windows のタスク・ポータルの停止と起動を行わない
    [switch]$RespectExecutionPolicy
)
. "$PSScriptRoot\common.ps1"
$ErrorActionPreference = "Stop"
$policyOption = if ($RespectExecutionPolicy) { @() } else { @("-ExecutionPolicy", "Bypass") }

$UpdateState = Join-Path $Data "update"
$RequestFile = Join-Path $UpdateState "request.json"
$ProgressFile = Join-Path $UpdateState "progress.json"
$Work = Join-Path $Root "update-work"
$Previous = Join-Path $Root "app-previous"
New-Item -ItemType Directory -Force $Logs, $UpdateState | Out-Null
$transcript = Join-Path $Logs ("update-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".log")
try { Start-Transcript -Path $transcript -Append | Out-Null } catch { }

function Get-AppVersion([string]$Folder) {
    $file = Join-Path $Folder "config\settings.py"
    if (-not (Test-Path $file)) { return "" }
    $line = Select-String -Path $file -Pattern '^APP_VERSION = "([\d.]+)"' -Encoding UTF8 | Select-Object -First 1
    if ($line) { return $line.Matches[0].Groups[1].Value }
    return ""
}

$From = Get-AppVersion $App
$To = ""

function Set-Progress([string]$State, [string]$Message) {
    $value = [ordered]@{ state = $State; message = $Message; from = $From; to = $To; at = (Get-Date).ToString("o"); log = $transcript }
    $temp = "$ProgressFile.tmp"
    [IO.File]::WriteAllText($temp, ($value | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
    Move-Item -Force $temp $ProgressFile
    Write-Host "[$State] $Message"
}

function Invoke-Captured {
    # 外部のプログラムを動かし、出力（文字列の配列）と終了コードを返す。出力は記録にも残す
    param([string]$Exe, [string[]]$Arguments, [string]$WorkingDirectory = $App)
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    Push-Location $WorkingDirectory
    try {
        $lines = @(& $Exe @Arguments 2>&1 | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
    } finally { Pop-Location; $ErrorActionPreference = $previousPreference }
    $lines | ForEach-Object { Write-Host "    $_" }
    return [pscustomobject]@{ Lines = $lines; Code = $code }
}

function Get-Reason($Result) {
    # セットアップが止まったときは「エラーが発生したため…」の次の行に理由が出る
    $lines = @($Result.Lines)
    for ($i = 0; $i -lt $lines.Count - 1; $i++) {
        if ($lines[$i] -match 'エラーが発生したため' -and $lines[$i + 1] -match '\S') { return $lines[$i + 1].Trim() }
    }
    $text = @($Result.Lines | Where-Object { $_ -match '\S' -and $_ -notmatch '^\s+at |^Traceback|^\s+File ' }) | Select-Object -Last 1
    if ($text) { return ($text -replace '^CommandError:\s*', '').Trim() }
    return "終了コード $($Result.Code)"
}

if (-not (Test-Path $RequestFile)) {
    Write-Host "更新の依頼がありません。"
    try { Stop-Transcript | Out-Null } catch { }
    exit 0
}
$request = Get-Content $RequestFile -Raw -Encoding UTF8 | ConvertFrom-Json
$To = "$($request.version)"
$dbBackup = $null
$installed = $false

try {
    # ---- 1. ダウンロードと確認（ポータルは動いたまま） ----
    Set-Progress "downloading" "$From から $To への更新を始めました。新しい版をダウンロードしています。"
    $arguments = @("manage.py", "portal_update", "download", $Work)
    if ($PackagePath) { $arguments += @("--package", $PackagePath) }
    $download = Invoke-Captured $Py $arguments
    if ($download.Code -ne 0) { throw "ダウンロードまたは確認に失敗しました：$(Get-Reason $download)" }
    $NewApp = ($download.Lines | Where-Object { $_ -match '\S' } | Select-Object -Last 1).Trim()
    if (-not (Test-Path (Join-Path $NewApp "windows\setup.ps1"))) { throw "展開した新しい版が見つかりません：$NewApp" }
    Set-Progress "verifying" "ダウンロードしたファイルを確かめました（壊れていない・選んだ版であることを確認）。"

    # ---- 2. ポータルを止めて、元に戻すための控えを取る ----
    Set-Progress "installing" "ポータルを止めて、元に戻すための控えを取っています。"
    if (-not $SkipSystem) { Stop-Portal }
    $db = Join-Path $Data "portal.sqlite3"
    if (Test-Path $db) {
        $backup = Invoke-Captured $Py @((Join-Path $App "windows\backup_db.py"), $Data)
        if ($backup.Code -ne 0) { throw "データベースの控えを取れませんでした：$(Get-Reason $backup)" }
        $dbBackup = Get-ChildItem (Join-Path $Data "backups") -Filter "portal-*.sqlite3" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    }
    robocopy $App $Previous /MIR /XD __pycache__ staticfiles /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "プログラムの控えを取れませんでした（robocopy $LASTEXITCODE）。" }

    # ---- 3. 新しい版のセットアップ（入力なし） ----
    Set-Progress "installing" "新しい版 $To に入れ替えています。"
    $setupArguments = @("-NoProfile") + $policyOption + @("-File", (Join-Path $NewApp "windows\setup.ps1"), "-Root", $Root, "-Unattended")
    if ($SkipSystem) { $setupArguments += @("-SkipSystem", "-SkipStaff") }
    if ($RespectExecutionPolicy) { $setupArguments += "-RespectExecutionPolicy" }
    $setup = Invoke-Captured "powershell.exe" $setupArguments $NewApp
    if ($setup.Code -ne 0) { throw "新しい版のセットアップに失敗しました：$(Get-Reason $setup)" }
    if ((Get-AppVersion $App) -ne $To) { throw "入れ替えたあとの版が $To になっていません。" }
    if (-not $SkipSystem -and -not (Wait-PortalRunning 90)) { throw "新しい版のポータルが起動しませんでした。" }
    $installed = $true
    Set-Progress "done" "$From から $To に更新しました。"
} catch {
    $reason = $_.Exception.Message
    Write-Host "更新できませんでした：$reason" -ForegroundColor Red
    $stage = (Get-Content $ProgressFile -Raw -Encoding UTF8 -ErrorAction SilentlyContinue | ConvertFrom-Json).state
    if ($stage -in @("downloading", "verifying")) {
        # まだ何も入れ替えていない（ポータルも動いたまま）
        Set-Progress "error" "$reason（ポータルは今の版 $From のまま動いています）"
    } else {
        Set-Progress "rolling_back" "うまくいかなかったため、元の版 $From に戻しています。理由：$reason"
        try {
            if (-not $SkipSystem) { Stop-Portal }
            if (Test-Path (Join-Path $Previous "manage.py")) {
                robocopy $Previous $App /MIR /XD __pycache__ staticfiles /NFL /NDL /NJH /NJS /NP | Out-Null
                if ($LASTEXITCODE -ge 8) { throw "元のプログラムを戻せませんでした（robocopy $LASTEXITCODE）。" }
            }
            if ($dbBackup) {
                $db = Join-Path $Data "portal.sqlite3"
                Remove-Item "$db-wal", "$db-shm" -ErrorAction SilentlyContinue
                Copy-Item $dbBackup.FullName $db -Force
            }
            $wheels = Join-Path $App "windows\wheels"
            if (Test-Path $wheels) {
                Invoke-Captured $Py @("-m", "pip", "install", "--disable-pip-version-check", "--no-index", "--find-links", $wheels, "-r", (Join-Path $App "requirements.txt")) | Out-Null
            }
            Invoke-Captured $Py @("manage.py", "collectstatic", "--noinput", "--verbosity=0") | Out-Null
            if (-not $SkipSystem) {
                foreach ($task in $TaskNames) { Enable-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue | Out-Null }
                Start-ScheduledTask -TaskName "$($TaskPrefix)_サーバー"
                if (-not (Wait-PortalRunning 90)) { throw "元の版のポータルが起動しませんでした。パソコンを再起動してください。" }
            }
            Set-Progress "rolled_back" "更新できなかったため、元の版 $From とデータに戻しました。理由：$reason"
        } catch {
            Set-Progress "error" "元の版に戻す途中でも問題が起きました：$($_.Exception.Message)。「バックアップから戻す.bat」と「ポータルを再起動.bat」を使うか、開発担当者に連絡してください。"
        }
    }
} finally {
    Remove-Item $RequestFile -ErrorAction SilentlyContinue
    if ($installed) { Remove-Item -Recurse -Force $Work -ErrorAction SilentlyContinue }
    try { Stop-Transcript | Out-Null } catch { }
}
if ($installed) { exit 0 } else { exit 1 }
