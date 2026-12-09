"""ポータル本体の更新に使う処理。

  python manage.py portal_update check [--force]   新しい版を確かめる（1時間ごとの処理から呼ぶ。6時間に1回だけ問い合わせる）
  python manage.py portal_update download <作業フォルダ> [--package ZIP]
      更新の依頼（request.json）の版をダウンロードして確かめ、展開したフォルダの場所を最後の行に出す
"""

from django.core.management.base import BaseCommand, CommandError

from portal.accounts import updates


class Command(BaseCommand):
    help = "ポータル本体の新しい版を確かめる・ダウンロードする"

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)
        check = sub.add_parser("check")
        check.add_argument("--force", action="store_true", help="前に確かめてから6時間たっていなくても確かめる")
        download = sub.add_parser("download")
        download.add_argument("work_dir")
        download.add_argument("--package", help="動作確認用：ダウンロードの代わりに使う ZIP")

    def handle(self, *args, action, **options):
        if action == "check":
            if not options["force"] and not updates.check_is_due():
                self.stdout.write("前に確かめてから6時間たっていないため、確かめませんでした。")
                return
            state = updates.check_for_update()
            if state["error"]:
                self.stdout.write(f"確かめられませんでした：{state['error']}")
            elif release := updates.available_release(state):
                self.stdout.write(f"新しい版があります：{release['version']}")
            else:
                self.stdout.write("今の版が最新です。")
            return
        try:
            folder = updates.download_requested(options["work_dir"], package=options.get("package"))
        except updates.UpdateError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(str(folder))
