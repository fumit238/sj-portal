# SJ業務ポータル：セットアップ・更新
# 「セットアップ・更新.bat」から起動します。初回はセットアップ、2回目以降（新しい版の ZIP から実行）は更新を行います。
# データ（C:\SJPortal\data）は更新しても消えません。
param(
    [string]$Root = "C:\SJPortal",
    [switch]$SkipSystem,   # 動作確認用：管理者権限・ファイアウォール・電源・自動起動の設定を行わない
    [switch]$SkipStaff,    # 動作確認用：最初の職員アカウントを作らない
    [switch]$RespectExecutionPolicy,
    [switch]$NoPause,
    [switch]$Unattended    # 画面の「ポータルの更新」から：入力を求めず、終わってもブラウザーを開かない（更新のときだけ使える）
)
. "$PSScriptRoot\common.ps1"
if ($Unattended) { $NoPause = $true }

$Host.UI.RawUI.WindowTitle = "SJ業務ポータル　セットアップ・更新"
$policyOption = if ($RespectExecutionPolicy) { "" } else { " -ExecutionPolicy Bypass" }
$respectOption = if ($RespectExecutionPolicy) { " -RespectExecutionPolicy" } else { "" }

Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "  SJ業務ポータル　セットアップ・更新" -ForegroundColor Cyan
Write-Host "==============================================" -ForegroundColor Cyan

# ---- 管理者として実行し直す ----
if (-not $SkipSystem -and -not (Assert-Admin)) {
    Write-Note "管理者の権限が必要です。「このアプリがデバイスに変更を加えることを許可しますか？」と出たら「はい」を押してください。"
    Start-PortalElevated $PSCommandPath "" -RespectExecutionPolicy:$RespectExecutionPolicy
    exit
}

Disable-ClickPause
New-Item -ItemType Directory -Force $Logs | Out-Null
$transcript = Join-Path $Logs ("setup-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".log")
try { Start-Transcript -Path $transcript -Append | Out-Null } catch { }
Write-Note "この画面の記録：$transcript"

try {
    $Source = (Resolve-Path (Split-Path -Parent $PSScriptRoot)).Path
    $Updating = Test-Path (Join-Path $Data ".env")

    # ---- 1. このパソコンの確認 ----
    Write-Step "1/9　このパソコンを確認しています"
    $os = Get-CimInstance Win32_OperatingSystem
    Write-Ok "Windows：$($os.Caption)（$($os.Version)）"
    if ($Updating) { Write-Ok "すでにセットアップ済みです。新しい版への【更新】を行います（データはそのまま残ります）。" }
    elseif ($Unattended) { throw "画面からの更新は、セットアップ済みのパソコンでだけ使えます。" }
    else { Write-Ok "初めてのセットアップを行います。" }

    # ---- 2. Python ----
    Write-Step "2/9　Python を探しています"
    $BasePython = $null
    # インストールした直後は PATH が更新されていないことがあるため、標準のインストール先も直接探す
    $installed = @(
        Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe",
                      "$env:LOCALAPPDATA\Python\pythoncore-3*\python.exe" -ErrorAction SilentlyContinue |
            Sort-Object { [int]($_.Directory.Name -replace '\D', '') } -Descending | Select-Object -ExpandProperty FullName
    )
    foreach ($candidate in @($installed) + @("py|-3.14", "py|-3.13", "py|-3.12", "python")) {
        $parts = $candidate.Split("|")
        try {
            $exe = & $parts[0] @($parts | Select-Object -Skip 1) -c "import sys; print(sys.executable if sys.version_info >= (3, 12) else '')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $exe -and (Test-Path $exe)) { $BasePython = $exe.Trim(); break }
        } catch { }
    }
    if (-not $BasePython) {
        Write-Warn "Python が見つかりません。手引きの「Python を入れる」の手順でインストールしてから、もう一度このファイルを実行してください。"
        if (-not $NoPause) {
            Write-Note "Python のダウンロードページを開きます。"
            Start-Process "https://www.python.org/downloads/windows/"
            Pause-End
        }
        exit 1
    }
    Write-Ok "Python：$BasePython"

    # ---- 3. 更新の前にポータルを止めてバックアップ ----
    if ($Updating) {
        Write-Step "3/9　更新の前に、ポータルを止めてバックアップします"
        if (-not $SkipSystem) { Stop-Portal }
        # アンインストール後のやり直しでは実行環境（venv）がないので、そのときは Python 本体を使う（標準の機能だけで動く）
        $backupPython = if (Test-Path $Py) { $Py } else { $BasePython }
        if (Test-Path (Join-Path $Data "portal.sqlite3")) {
            if ((Invoke-Native $backupPython @((Join-Path $PSScriptRoot "backup_db.py"), $Data)) -ne 0) { throw "更新の前のバックアップに失敗しました。" }
            Write-Ok "バックアップしました：$Backups"
        }
    } else {
        Write-Step "3/9　（初回なので、バックアップは不要です）"
    }

    # ---- 4. プログラムを C:\SJPortal\app に置く ----
    Write-Step "4/9　プログラムを $App に置いています"
    New-Item -ItemType Directory -Force $Root, $Data, $Backups, $Logs | Out-Null
    if ($Source -ne $App) {
        robocopy $Source $App /MIR /XD .git .venv venv data staticfiles __pycache__ /XF .env *.sqlite3 /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "プログラムのコピーに失敗しました（robocopy $LASTEXITCODE）。" }
    }
    Write-Ok "プログラムを置きました。"

    # ---- 5. Python の実行環境と部品 ----
    Write-Step "5/9　必要な部品をインストールしています（1〜2分。下に進み具合が表示されます）"
    if (-not (Test-Path $Py)) {
        Write-Note "Python の実行環境を作っています…"
        if ((Invoke-Native $BasePython @("-m", "venv", $Venv)) -ne 0) { throw "Python の実行環境を作れませんでした。" }
    }
    $requirements = Join-Path $App "requirements.txt"
    $wheels = Join-Path $App "windows\wheels"
    $installed = $false
    if (Test-Path $wheels) {
        Write-Note "プログラムに同梱した部品から入れています（インターネットは使いません）。"
        $installed = (Invoke-Native $Py @("-m", "pip", "install", "--disable-pip-version-check", "--no-index", "--find-links", $wheels, "-r", $requirements)) -eq 0
    }
    if (-not $installed) {
        Write-Note "インターネットから部品をダウンロードしています（つながらない場合は数分で中止します）。"
        $installed = (Invoke-Native $Py @("-m", "pip", "install", "--disable-pip-version-check", "--timeout", "20", "--retries", "2", "-r", $requirements)) -eq 0
    }
    if (-not $installed) { throw "部品のインストールに失敗しました。インターネットにつながっているか確かめて、もう一度実行してください。" }
    Write-Ok "部品をインストールしました。"

    # ---- 6. 設定ファイル（初回だけ） ----
    Write-Step "6/9　設定ファイルを確認しています"
    $EnvFile = Join-Path $Data ".env"
    if (-not (Test-Path $EnvFile)) {
        $secret = & $Py -c "import secrets; print(secrets.token_urlsafe(50))"
        $contact = ""
        if (-not $NoPause) {
            $contact = Read-Host "  画面の下に表示する問い合わせ先を入力してください（例：就職課 内線1234。あとで変更もできます。空欄でも可）"
        }
        $lines = @(
            "# SJ業務ポータルの設定（このファイルはほかの人に渡さないでください）",
            "DJANGO_SECRET_KEY=$secret",
            "DJANGO_DEBUG=0",
            "# 学内ネットワークで http のまま使うため 0",
            "DJANGO_HTTPS=0",
            "# アドレス（番号）が変わっても開けるように、どのアドレスでも受け付ける",
            "DJANGO_ALLOWED_HOSTS=*",
            "PORTAL_ORGANIZATION=札幌大学 就職課",
            "PORTAL_CONTACT=$contact",
            "PORTAL_SHIFT_DEADLINE_DAY=25",
            "PORTAL_PORT=$Port",
            "# バックアップを別の場所（USBメモリなど）にもコピーする場合はフォルダを書く（例：E:\SJPortalバックアップ）",
            "BACKUP_COPY_DIR="
        )
        [IO.File]::WriteAllLines($EnvFile, $lines, (New-Object Text.UTF8Encoding($false)))
        Write-Ok "設定ファイルを作りました：$EnvFile"
    } else {
        Write-Ok "今の設定ファイルをそのまま使います。"
    }

    # ---- 7. データベースと画面ファイル ----
    Write-Step "7/9　データベースと画面のファイルを準備しています"
    Invoke-Manage migrate --noinput --verbosity=0
    Invoke-Manage collectstatic --noinput --verbosity=0
    Invoke-Manage check
    Write-Ok "準備ができました。"

    # ---- 8. 最初の職員アカウント（初回だけ） ----
    Write-Step "8/9　職員アカウントを確認しています"
    Push-Location $App
    $staffCount = & $Py manage.py shell -c "from portal.accounts.models import RoleGrant; print(RoleGrant.objects.filter(role='staff').count())" 2>$null
    Pop-Location
    if ([int]($staffCount | Select-Object -Last 1) -gt 0) {
        Write-Ok "職員アカウントはすでにあります。"
    } elseif ($SkipStaff) {
        Write-Warn "（動作確認のため、職員アカウントの作成を省略しました）"
    } else {
        Write-Note "最初の職員アカウントを作ります。ほかの職員とSJのアカウントは、あとでポータルの画面から作れます。"
        Write-Note "メールアドレス・名前・パスワード（2回）を順に入力します。入力に誤りがあると理由が表示されるので、その場で入力し直してください。"
        Write-Note "パスワードは入力しても画面に表示されません。8文字以上で、数字だけ・よく使われるものは使えません。"
        Invoke-Manage bootstrap_staff
        Write-Ok "職員アカウントを作りました。"
    }

    # ---- 9. Windows の設定（ファイアウォール・電源・自動起動） ----
    if ($SkipSystem) {
        Write-Step "9/9　（動作確認のため、Windows の設定を省略しました）"
    } else {
        Write-Step "9/9　Windows の設定をしています"
        if (-not (Get-NetFirewallRule -DisplayName $FirewallRuleName -ErrorAction SilentlyContinue)) {
            New-NetFirewallRule -DisplayName $FirewallRuleName -Direction Inbound -Protocol TCP -LocalPort $Port -Action Allow -Profile Any | Out-Null
        }
        Write-Ok "ほかのパソコンからつながるように、ファイアウォールで入口 $Port を許可しました。"

        Save-PowerSettings
        powercfg /change standby-timeout-ac 0 | Out-Null
        powercfg /change hibernate-timeout-ac 0 | Out-Null
        powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0 | Out-Null
        powercfg /setactive SCHEME_CURRENT | Out-Null
        Write-Ok "電源につないでいる間は、スリープしない・ふたを閉じても動き続ける設定にしました。"

        $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Highest
        $ps = "-NoProfile$policyOption -WindowStyle Hidden -File"
        $common = @{ Principal = $principal; Force = $true }
        $serverSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
            -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
        Register-ScheduledTask -TaskName "$($TaskPrefix)_サーバー" -Description "SJ業務ポータルを動かします（パソコンの起動時に自動で開始）" `
            -Action (New-ScheduledTaskAction -Execute "powershell.exe" -Argument "$ps `"$App\windows\start-server.ps1`"") `
            -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $serverSettings @common | Out-Null
        $jobSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)
        $hourly = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddMinutes(5) -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Days 3650)
        Register-ScheduledTask -TaskName "$($TaskPrefix)_期限処理" -Description "業務依頼の返答期限の通知・期限切れの処理（1時間ごと）" `
            -Action (New-ScheduledTaskAction -Execute "powershell.exe" -Argument "$ps `"$App\windows\deadline.ps1`"") `
            -Trigger $hourly -Settings $jobSettings @common | Out-Null
        Register-ScheduledTask -TaskName "$($TaskPrefix)_バックアップ" -Description "データベースのバックアップ（毎日12時。電源が切れていた場合は次に起動したとき）" `
            -Action (New-ScheduledTaskAction -Execute "powershell.exe" -Argument "$ps `"$App\windows\backup.ps1`"") `
            -Trigger (New-ScheduledTaskTrigger -Daily -At "12:00") -Settings $jobSettings @common | Out-Null
        Write-Ok "パソコンを起動するとポータルも自動で起動するようにしました。期限処理（1時間ごと）とバックアップ（毎日）も自動で行います。"

        # 画面の「ポータルの更新」から起動する更新のタスク（決まった時刻には動かない）。
        # 画面からの更新の途中（このタスクの中でこのセットアップが動いている）ときは、登録し直さない
        $updateTaskName = "$($TaskPrefix)_更新"
        $updateTask = Get-ScheduledTask -TaskName $updateTaskName -ErrorAction SilentlyContinue
        if (-not $updateTask -or $updateTask.State -ne "Running") {
            $updateSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
                -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew
            Register-ScheduledTask -TaskName $updateTaskName -Description "画面の「ポータルの更新」から起動され、新しい版をダウンロードして入れ替えます（失敗したら元に戻します）" `
                -Action (New-ScheduledTaskAction -Execute "powershell.exe" -Argument "$ps `"$App\windows\update.ps1`"$respectOption") `
                -Settings $updateSettings @common | Out-Null
        }
        Write-Ok "職員の画面（管理 → ポータルの更新）から、新しい版に更新できるようにしました。"

        # 管理用のショートカット（C:\SJPortal とデスクトップ）
        $tools = @{
            "ポータルの状態とアドレスを確認.bat" = "status.ps1"
            "ポータルを再起動.bat" = "restart.ps1"
            "ポータルを止める.bat" = "stop.ps1"
            "今すぐバックアップ.bat" = "backup.ps1"
            "バックアップから戻す.bat" = "restore.ps1"
        }
        foreach ($name in $tools.Keys) {
            $script = $tools[$name]
            $toolOption = if ($script -in @("restart.ps1", "stop.ps1", "restore.ps1")) { $respectOption } else { "" }
            $bat = "@echo off`r`npowershell.exe -NoProfile$policyOption -File `"$App\windows\$script`" -Pause$toolOption`r`n"
            [IO.File]::WriteAllText((Join-Path $Root $name), $bat, [Text.Encoding]::Default)
        }
        # アンインストールは自分自身のフォルダを消すため、別の画面で起動してこの .bat はすぐ終わらせる
        $uninstallBat = "@echo off`r`nstart `"`" powershell.exe -NoProfile$policyOption -File `"$App\windows\uninstall.ps1`"$respectOption`r`n"
        [IO.File]::WriteAllText((Join-Path $Root "アンインストール（元に戻す）.bat"), $uninstallBat, [Text.Encoding]::Default)
        $desktop = [Environment]::GetFolderPath("CommonDesktopDirectory")
        [IO.File]::WriteAllText((Join-Path $desktop $ShortcutNames[0]), "[InternetShortcut]`r`nURL=http://localhost:$Port/`r`n", [Text.Encoding]::Default)
        [IO.File]::WriteAllText((Join-Path $desktop $ShortcutNames[1]), "[InternetShortcut]`r`nURL=http://localhost:$Port/portal-address/`r`n", [Text.Encoding]::Default)
        # ショートカットを作る Windows の仕組み（WScript.Shell）は、日本語版以外の Windows では日本語の名前で保存できないため、
        # 英数字の名前で作ってから付け替える
        $shell = New-Object -ComObject WScript.Shell
        $linkTemp = Join-Path $desktop "sj-portal-folder.lnk"
        $link = $shell.CreateShortcut($linkTemp)
        $link.TargetPath = $Root; $link.Save()
        Move-Item -LiteralPath $linkTemp -Destination (Join-Path $desktop $ShortcutNames[2]) -Force
        Write-Ok "デスクトップに「SJ業務ポータル」「SJ業務ポータルのアドレス（掲示用）」「SJ業務ポータル（管理用フォルダ）」を作りました。"

        Start-ScheduledTask -TaskName "$($TaskPrefix)_サーバー"
        if (Wait-PortalRunning 60) { Write-Ok "ポータルが起動しました。" }
        else { Write-Warn "ポータルの起動を確認できませんでした。「ポータルの状態とアドレスを確認.bat」で確かめてください。" }
    }

    # ---- 完了 ----
    $urls = Get-PortalUrls
    Write-Host ""
    Write-Host "==============================================" -ForegroundColor Green
    Write-Host "  完了しました" -ForegroundColor Green
    Write-Host "==============================================" -ForegroundColor Green
    Write-Host "  このパソコンでは：http://localhost:$Port/"
    if ($urls.Urls.Count -gt 0) { Write-Host "  ほかのパソコンからは：$($urls.Urls[0])　（変わることがあります）" -ForegroundColor Yellow }
    Write-Host "  デスクトップの「SJ業務ポータルのアドレス（掲示用）」を開くと、SJに伝えるアドレスと QRコードを印刷できます。"
    if (-not $SkipSystem -and -not $NoPause) { Start-Process "http://localhost:$Port/portal-address/" }
} catch {
    Write-Host ""
    Write-Host "エラーが発生したため、途中で止まりました。" -ForegroundColor Red
    Write-Host $_.Exception.Message -ForegroundColor Red
    Write-Host "この画面の写真と、記録ファイル（$transcript）を開発担当者に送ってください。"
    try { Stop-Transcript | Out-Null } catch { }
    if (-not $NoPause) { Pause-End }
    exit 1
}
try { Stop-Transcript | Out-Null } catch { }
if (-not $NoPause) { Pause-End }
