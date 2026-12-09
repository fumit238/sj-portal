from pathlib import PureWindowsPath

from django import forms
from django.contrib.auth import get_user_model

from portal.accounts.fields import RecipientField
from portal.accounts.models import RoleGrant
from portal.accounts.team_access import active_recipients


MAX_ATTACHMENT_SIZE = 5 * 1024 * 1024
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".pptx", ".png", ".jpg", ".jpeg", ".txt"}


def attachment_name(upload):
    return PureWindowsPath(upload.name).name


def active_staff():
    return get_user_model().objects.filter(
        is_active=True, role_grants__role=RoleGrant.Role.STAFF,
    ).order_by("display_name", "email")


class MessageForm(forms.Form):
    client_key = forms.UUIDField(widget=forms.HiddenInput)
    body = forms.CharField(
        label="メッセージ", max_length=4000, required=False, widget=forms.Textarea(attrs={"rows": 4}),
        error_messages={"max_length": "メッセージは4000文字以内で入力してください。"},
    )
    attachment = forms.FileField(
        label="添付ファイル", required=False, max_length=255,
        help_text="PDF・Word・Excel・PowerPoint・PNG・JPEG・テキスト。1ファイル、5 MBまで。",
        widget=forms.ClearableFileInput(attrs={"accept": ",".join(sorted(ALLOWED_EXTENSIONS))}),
        error_messages={"empty": "中身のあるファイルを選んでください。", "max_length": "ファイル名が長すぎます。"},
    )

    def clean_attachment(self):
        upload = self.cleaned_data["attachment"]
        if upload is None:
            return None
        filename = attachment_name(upload)
        if not filename or any(ord(character) < 32 for character in filename):
            raise forms.ValidationError("ファイル名を変更してから添付してください。")
        if PureWindowsPath(filename).suffix.lower() not in ALLOWED_EXTENSIONS:
            raise forms.ValidationError("案内にある形式のファイルを選んでください。")
        if upload.size > MAX_ATTACHMENT_SIZE:
            raise forms.ValidationError("添付ファイルは5 MB以内にしてください。")
        return upload

    def clean(self):
        cleaned = super().clean()
        if "body" in cleaned and "attachment" in cleaned and not cleaned["body"] and not cleaned["attachment"]:
            self.add_error("body", "メッセージを入力するか、ファイルを添付してください。")
        return cleaned


class StartForm(MessageForm):
    """新しい会話。職員は SJ を、SJ は職員を宛先に選ぶ。"""

    recipient = RecipientField(
        queryset=get_user_model().objects.none(), label="宛先のSJアカウント", empty_label="宛先を選択",
        error_messages={"required": "宛先を選んでください。", "invalid_choice": "有効なSJアカウントを選んでください。"},
    )
    field_order = ["recipient", "body", "attachment", "client_key"]

    def __init__(self, *args, sender_role=RoleGrant.Role.STAFF, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["recipient"]
        if sender_role == RoleGrant.Role.SJ:
            field.queryset = active_staff()
            field.label = "宛先の職員"
            field.error_messages["invalid_choice"] = "有効な職員を選んでください。"
        else:
            field.queryset = active_recipients()
