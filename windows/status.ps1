# SJ業務ポータル：状態とアドレスの確認
param([string]$Root = "C:\SJPortal", [switch]$Pause)
. "$PSScriptRoot\common.ps1"
$Host.UI.RawUI.WindowTitle = "SJ業務ポータル　状態とアドレス"

Write-Step "ポータルの状態"
if (Test-PortalRunning) { Write-Ok "動いています。" }
else { Write-Warn "止まっています。「ポータルを再起動.bat」を実行してください。直らない場合はパソコンを再起動してください。" }

Write-Step "サーバーのパソコンのネットワーク"
$net = Get-NetworkSummary
if ($net.Wired) { Write-Ok "有線LANでつながっています。" }
if ($net.WifiNames.Count -gt 0) {
    Write-Ok "Wi-Fi「$($net.WifiNames -join '」「')」につながっています。SJ にはこの Wi-Fi につないでもらいます。"
} elseif ($net.Wireless) {
    Write-Ok "Wi-Fi につながっています（名前は読み取れませんでした。画面右下のネットワークのアイコンで確かめてください）。"
}
if (-not $net.Wired -and -not $net.Wireless) {
    Write-Warn "ネットワークにつながっていません。誰もポータルを開けない状態です。"
    Write-Warn "学内 Wi-Fi の名前が変わった可能性があります。画面右下のネットワークのアイコンから、学内 Wi-Fi につなぎ直してください。"
    Write-Warn "つなぎ直したら、このファイルをもう一度実行してアドレスを確かめてください（ポータルの中身は消えていません）。"
}

Write-Step "ほかのパソコン・スマートフォンから開くアドレス"
$urls = Get-PortalUrls
if ($urls.Urls.Count -eq 0) {
    Write-Warn "アドレスがありません（ネットワークにつながっていません）。上の案内に従ってつなぎ直してください。"
} else {
    foreach ($url in $urls.Urls) { Write-Host "  $url" -ForegroundColor Yellow }
    Write-Note "パソコン名で開ける場合もあります：$($urls.ByName)"
    Write-Note "※ アドレスは、ネットワークにつなぎ直したときなどに変わることがあります。"
    Write-Note "  変わったら、デスクトップの「SJ業務ポータルのアドレス（掲示用）」を開いて印刷し直してください。"
}

Write-Step "バックアップ"
$latest = Get-ChildItem $Backups -Filter "portal-*.sqlite3" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($latest) {
    $age = (Get-Date) - $latest.LastWriteTime
    Write-Ok "最新：$($latest.LastWriteTime.ToString('yyyy年M月d日 H:mm'))（$($latest.Name)）"
    if ($age.TotalDays -gt 2) { Write-Warn "2日以上バックアップが取れていません。「今すぐバックアップ.bat」を実行してください。" }
} else {
    Write-Warn "バックアップがまだありません。「今すぐバックアップ.bat」を実行してください。"
}

Write-Step "ディスクの空き"
$drive = Get-PSDrive -Name ($Root.Substring(0, 1))
$freeGb = [math]::Round($drive.Free / 1GB, 1)
if ($freeGb -lt 5) { Write-Warn "空きが少なくなっています：$freeGb GB" } else { Write-Ok "$freeGb GB" }

if ($Pause) { Pause-End }
