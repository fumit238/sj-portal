from django import forms
from django.contrib.auth import get_user_model

from portal.accounts.fields import RecipientField
from portal.accounts.team_access import active_recipients
from .models import Announcement


class VersionForm(forms.Form):
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)


class AnnouncementForm(forms.ModelForm):
    target_recipient = RecipientField(
        queryset=get_user_model().objects.none(), label="宛先のSJアカウント", empty_label="宛先を選択",
        error_messages={"required": "宛先を選んでください。", "invalid_choice": "現在有効なSJアカウントを選んでください。"},
    )
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    submission_key = forms.UUIDField(widget=forms.HiddenInput)

    class Meta:
        model = Announcement
        fields = ("target_recipient", "title", "body")
        labels = {"title": "件名", "body": "本文"}
        widgets = {"body": forms.Textarea(attrs={"rows": 8})}
        error_messages = {
            "title": {"required": "件名を入力してください。", "max_length": "件名は120文字以内で入力してください。"},
            "body": {"required": "本文を入力してください。"},
        }

    def __init__(self, *args, individual=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.individual = individual if self.instance._state.adding else self.instance.target_recipient_id is not None
        if self.individual:
            self.fields["target_recipient"].queryset = active_recipients()
        else:
            self.fields.pop("target_recipient")
        if self.instance._state.adding:
            self.fields.pop("version")
        else:
            self.fields.pop("submission_key")
            self.initial["version"] = self.instance.version
