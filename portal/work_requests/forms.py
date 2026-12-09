from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Count, Q
from django.utils import timezone

from portal.accounts.fields import RecipientField
from portal.accounts.team_access import active_recipients
from portal.tasks.access import CLOSED_STATUSES
from portal.tasks.models import TaskAssignment

from .models import WorkRequest


class LoadAwareRecipientField(RecipientField):
    """宛先の選択肢に、依頼受付状況と未完了の主担当件数を添える。"""

    def label_from_instance(self, member):
        base = super().label_from_instance(member)
        try:
            status = member.task_availability.get_status_display()
        except ObjectDoesNotExist:
            status = "未申告"
        count = getattr(member, "open_primary_count", None)
        load = f"・主担当{count}件" if count is not None else ""
        return f"{base}｜{status}{load}"


def recipients_with_load():
    open_primary = Q(task_links__role=TaskAssignment.Role.PRIMARY) & ~Q(task_links__task__status__in=CLOSED_STATUSES)
    return active_recipients().select_related("task_availability").annotate(
        open_primary_count=Count("task_links", filter=open_primary),
    )


class WorkRequestForm(forms.ModelForm):
    recipient = LoadAwareRecipientField(
        queryset=get_user_model().objects.none(), label="宛先のSJ", empty_label="宛先を選択",
        help_text="括弧の後ろは、本人が申告した依頼受付状況と、未完了の主担当件数です。",
        error_messages={"required": "宛先を選んでください。", "invalid_choice": "有効なSJアカウントを選んでください。"},
    )
    submission_key = forms.UUIDField(widget=forms.HiddenInput)
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)

    class Meta:
        model = WorkRequest
        fields = ("recipient", "share_title", "private_detail", "estimated_minutes", "reply_due_at", "work_due_date")
        labels = {
            "share_title": "業務名（仕事分担表に表示）",
            "private_detail": "依頼内容",
            "estimated_minutes": "作業時間の目安（分）",
            "reply_due_at": "返答期限（日本時間）",
            "work_due_date": "作業期限",
        }
        help_texts = {
            "share_title": "引き受けられると、この名前で仕事分担表に載り、SJ全員と職員が見られます。",
            "private_detail": "就職課の職員全員と、宛先のSJに表示されます。他のSJには表示されません。",
            "estimated_minutes": "例：30。わからない場合は空欄にします。",
            "reply_due_at": "この日時を過ぎると、依頼は自動で「期限切れ」になります。",
        }
        widgets = {
            "private_detail": forms.Textarea(attrs={"rows": 6}),
            "estimated_minutes": forms.NumberInput(attrs={"inputmode": "numeric", "min": 0}),
            "reply_due_at": forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
            "work_due_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance._state.adding:
            self.fields.pop("version")
        else:
            self.fields.pop("submission_key")
            self.initial["version"] = self.instance.version
        if self.instance.sent_at:
            self.fields.pop("recipient")
        else:
            self.fields["recipient"].queryset = recipients_with_load()
        for name in ("share_title", "private_detail"):
            self.fields[name].error_messages["required"] = "この項目を入力してください。"

    def clean(self):
        cleaned = super().clean()
        reply_due = cleaned.get("reply_due_at")
        work_due = cleaned.get("work_due_date")
        if reply_due and reply_due <= timezone.now():
            self.add_error("reply_due_at", "これから先の日時を指定してください。")
        if work_due and work_due < timezone.localdate():
            self.add_error("work_due_date", "今日以降の日付を指定してください。")
        if reply_due and work_due and timezone.localdate(reply_due) > work_due:
            self.add_error("reply_due_at", "返答期限は作業期限の日までに設定してください。")
        return cleaned


class ActionForm(forms.Form):
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    action = forms.ChoiceField(choices=[(name, name) for name in ("send", "accept", "decline", "discuss", "comment", "cancel")])
    note = forms.CharField(required=False, max_length=2000)
