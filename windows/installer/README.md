# 就職課のサーバーPCに配布するインストーラー

ふだんは、新しい版を GitHub の main に送ると GitHub Actions（`.github/workflows/release.yml`）がこのインストーラーを自動で作り（Python の公式インストーラーを同梱。署名なし）、まっさらな Windows で試してからリリースに付けます。手で作るのは、大学の証明書で署名したいときだけです。

就職課の職員とSJは、運用開始後にブラウザーでポータルのURLを開きます。インストーラーは、学内で承認を受けたサーバーPCに導入するためのものです。

## 準備

- ビルド用のWindows PCに、Git、Python 3.12以降、[Inno Setup](https://jrsoftware.org/isinfo.php) を用意します。
- Python を同梱する場合は、python.org の `python-3.x.y-amd64.exe` をダウンロードし、SHA-256 と署名（Python Software Foundation）を確かめてから `--python-installer` に指定します。
- 署名する場合は、[Windows SDK](https://developer.microsoft.com/windows/downloads/windows-sdk/) の SignTool と、大学のIT担当が承認したコード署名用の証明書を用意します。以下の例は、秘密鍵を利用できる証明書が、ビルドするユーザーの Windows 証明書ストアの「個人」にある場合です。運用するPCで信頼される証明書と、指定されたRFC 3161の時刻認証URLを使います。
- インストーラーには、Gitのコミットに含まれるアプリとパッケージだけを収録します。変更中のコードを入れる場合は、先にコミットします。本番の設定やデータベースは別の場所に保管します。

## IT担当に渡すファイルを作る

次の例はリポジトリのフォルダを開いたPowerShellで実行します。ISCCとSignToolのパス、証明書の拇印、時刻認証URLを、確認した値に変更してください。

```powershell
py -3.14 .\windows\installer\build.py `
  --iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" `
  --signtool "<Windows SDKのsigntool.exeのフルパス>" `
  --thumbprint "<証明書の拇印>" `
  --timestamp-url "<指定の時刻認証URL>"
```

実行すると、同梱するPowerShellファイルとインストーラーに署名し、すべての署名を確認してから `dist\SJPortalSetup-<版>.exe` を作ります。証明書の拇印は証明書を選ぶためのIDです。秘密鍵は配布ファイルやGitHubに入れません。署名で使うツールや秘密鍵の管理方法を大学が指定している場合は、その方法に従ってください。 [SignToolの仕様](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool)

ビルドだけを試す場合は `--iscc` のみで実行できます。署名なしの出力は、初めて開くときに Windows SmartScreen の警告が出ます。

## 対象PCで確認する

1. Windowsでインストーラーを右クリックし、「プロパティ」「デジタル署名」から、発行元と署名の状態を確認します。
2. IT担当が、初回のセットアップと更新を試します（Python を同梱していない場合は、先に Python 3.12 以降を用意します）。インストーラーから開くPowerShellと、導入後に登録する自動起動・管理用コマンドは、PCに設定された実行ポリシーに従います。
3. 起動、別端末からの接続、再起動後の自動起動、更新前バックアップを確かめます。導入後は利用者にURLを案内します。更新時も同じ署名済みの配布方法を使います。

署名は発行元と改変の有無を確認するためのものです。管理者の確認と、対象PCの設定に従った警告の有無は、実機で確認してください。 [Microsoftの署名と警告の説明](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/smartscreen-reputation)
