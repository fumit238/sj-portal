"""最初の職員アカウントを作る（セットアップから呼ばれる）。

画面（コンソール）から実行したときは、入力に誤りがあれば日本語で理由を表示して、その場で入力し直してもらう。
引数（--email / --name）を省略すると、その場で聞く。
画面から実行していないとき（自動処理・テスト）は、誤りがあれば日本語のエラーで終了する。
"""
import sys
from getpass import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction

from portal.accounts.models import RoleGrant
from portal.collaboration.models import AuditEvent

EMAIL_EXAMPLE = "例：yamada@example.ac.jp"


class Retry(Exception):
    """入力し直してもらう理由（日本語）。"""


class Command(BaseCommand):
    help = "最初の職員アカウントを作ります（メールアドレスでログインします）。"

    def add_arguments(self, parser):
        parser.add_argument("--email", help="ログインに使うメールアドレス（省略するとその場で聞く）")
        parser.add_argument("--name", help="画面に表示する名前（省略するとその場で聞く）")

    # ---- 入力の受け取り ----
    def _interactive(self):
        try:
            return sys.stdin.isatty()
        except (AttributeError, ValueError):
            return False

    def _read(self, prompt, secret=False):
        try:
            return getpass(prompt) if secret else input(prompt)
        except (EOFError, KeyboardInterrupt):
            raise CommandError("入力が中断されました。もう一度「セットアップ・更新.bat」を実行してください。") from None

    def _ask(self, prompt, check, given=None, secret=False):
        """check(値) が Retry を出したら、画面からの実行なら聞き直す。"""
        value = given
        while True:
            if value is None:
                if not self._interactive():
                    raise CommandError(f"{prompt}が指定されていません。")
                value = self._read(f"  {prompt}：", secret)
            try:
                return check(value)
            except Retry as problem:
                if not self._interactive():
                    raise CommandError(str(problem)) from None
                self.stdout.write(self.style.WARNING(f"  ！ {problem} もう一度入力してください。"))
                value = None

    # ---- 入力のチェック ----
    def _check_email(self, value):
        email = (value or "").strip().lower()
        if not email:
            raise Retry(f"メールアドレスが空欄です（{EMAIL_EXAMPLE}）。")
        if len(email) > 254:
            raise Retry("メールアドレスが長すぎます。")
        try:
            validate_email(email)
        except ValidationError:
            raise Retry(f"メールアドレスの形になっていません（{EMAIL_EXAMPLE}）。全角文字や空白が入っていないかも確かめてください。") from None
        if get_user_model().objects.filter(email=email).exists():
            raise Retry("このメールアドレスはすでに登録されています。別のメールアドレスを入力してください。")
        return email

    def _check_name(self, value):
        name = (value or "").strip()
        if not name:
            raise Retry("名前が空欄です（例：就職課 山田）。")
        if len(name) > 100:
            raise Retry("名前は100文字以内にしてください。")
        return name

    def _ask_password(self, user):
        while True:
            first = self._read("  パスワード（入力しても画面には表示されません）：", secret=True)
            second = self._read("  確認のため、もう一度同じパスワード：", secret=True)
            try:
                if not first:
                    raise Retry("パスワードが空欄です。")
                if first != second:
                    raise Retry("2回入力したパスワードが一致しません。")
                try:
                    validate_password(first, user)
                except ValidationError as error:
                    raise Retry(" ".join(error.messages)) from None
                return first
            except Retry as problem:
                if not self._interactive():
                    raise CommandError(str(problem)) from None
                self.stdout.write(self.style.WARNING(f"  ！ {problem} もう一度入力してください。"))

    def handle(self, *args, **options):
        email = self._ask("ログインに使うメールアドレス", self._check_email, options.get("email"))
        name = self._ask("画面に表示する名前（例：就職課 山田）", self._check_name, options.get("name"))
        user = get_user_model()(email=email, display_name=name, must_change_password=False)
        password = self._ask_password(user)

        try:
            with transaction.atomic():
                user.set_password(password)
                user.save(force_insert=True)
                RoleGrant.objects.create(user=user, role=RoleGrant.Role.STAFF, granted_by=user)
                AuditEvent.objects.create(subject_user=user, action="account.staff_created")
        except IntegrityError:
            if get_user_model().objects.filter(email=email).exists():
                raise CommandError("このメールアドレスはすでに登録されています。") from None
            raise
        self.stdout.write(self.style.SUCCESS(f"職員アカウントを作りました：{name}（{email}）"))
