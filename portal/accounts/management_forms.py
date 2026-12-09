from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import password_validators_help_text_html, validate_password
from django.core.exceptions import ValidationError
from django.utils.html import format_html

from .models import LOGIN_ID_PATTERN


class TemporaryPasswordForm(forms.Form):
    password1 = forms.CharField(
        label="初期パスワード",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        error_messages={"required": "初期パスワードを入力してください。"},
    )
    password2 = forms.CharField(
        label="初期パスワード（確認）",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="初期パスワードをもう一度入力してください。",
        error_messages={"required": "確認欄に初期パスワードを入力してください。"},
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["password1"].help_text = format_html(
            "本人に個別に伝えるパスワードを設定してください。本人は初回ログイン時に自分のパスワードに変更します。{}",
            password_validators_help_text_html(),
        )

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get("password1")
        confirm = cleaned.get("password2")
        if password is None or confirm is None:
            return cleaned
        if password != confirm:
            self.add_error("password2", "パスワードが一致しません。")
            return cleaned

        user = self.user
        if user is None and ("login_id" in cleaned or "email" in cleaned):
            user = get_user_model()(
                login_id=cleaned.get("login_id"), email=cleaned.get("email"),
                display_name=cleaned.get("display_name", ""),
            )
        try:
            validate_password(password, user)
        except ValidationError as error:
            self.add_error("password1", error)
        return cleaned


def _login_id_field():
    return forms.RegexField(
        LOGIN_ID_PATTERN,
        label="ログインID",
        max_length=50,
        help_text="例：sj001。先頭は半角英数字、以降は半角英数字・ピリオド・ハイフン・アンダースコアが使えます。",
        error_messages={"invalid": "ログインIDを半角英数字で始め、指定の文字で入力してください。"},
    )


def _email_field():
    return forms.EmailField(
        label="メールアドレス", max_length=254,
        help_text="職員はこのメールアドレスでログインします。",
        error_messages={"invalid": "メールアドレスの形で入力してください。"},
    )


class MemberCreationForm(TemporaryPasswordForm):
    """SJアカウントの追加。"""

    display_name = forms.CharField(label="表示名", max_length=100)
    login_id = _login_id_field()
    field_order = ["display_name", "login_id", "password1", "password2"]

    def clean_login_id(self):
        login_id = self.cleaned_data["login_id"].lower()
        if get_user_model().objects.filter(login_id=login_id).exists():
            raise forms.ValidationError("このログインIDは登録済みです。")
        return login_id


class StaffCreationForm(TemporaryPasswordForm):
    """職員アカウントの追加。"""

    display_name = forms.CharField(label="表示名", max_length=100)
    email = _email_field()
    field_order = ["display_name", "email", "password1", "password2"]

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if get_user_model().objects.filter(email=email).exists():
            raise forms.ValidationError("このメールアドレスは登録済みです。")
        return email


class AccountEditForm(forms.Form):
    """表示名と、ログインに使うID（SJはログインID、職員はメールアドレス）の変更。"""

    display_name = forms.CharField(label="表示名", max_length=100)

    def __init__(self, *args, account, staff, **kwargs):
        super().__init__(*args, **kwargs)
        self.account = account
        self.staff = staff
        if staff:
            self.fields["email"] = _email_field()
            self.initial.setdefault("email", account.email)
        else:
            self.fields["login_id"] = _login_id_field()
            self.initial.setdefault("login_id", account.login_id)
        self.initial.setdefault("display_name", account.display_name)

    def _unique(self, field, value, message):
        if get_user_model().objects.filter(**{field: value}).exclude(pk=self.account.pk).exists():
            raise forms.ValidationError(message)
        return value

    def clean_email(self):
        return self._unique("email", self.cleaned_data["email"].strip().lower(), "このメールアドレスは登録済みです。")

    def clean_login_id(self):
        return self._unique("login_id", self.cleaned_data["login_id"].strip().lower(), "このログインIDは登録済みです。")
