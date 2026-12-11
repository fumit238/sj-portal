from datetime import datetime

from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone

from portal.accounts.fields import RecipientField
from portal.accounts.models import RoleGrant


REPORT_FIELD_NAMES = (
    "work_date", "reference_started_at", "reference_ended_at", "work_summary", "handover",
)


class ReportForm(forms.Form):
    work_date = forms.DateField(
        label="出勤日", input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    start_time = forms.TimeField(
        label="出勤時刻（参考）", input_formats=["%H:%M"],
        widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
    )
    end_time = forms.TimeField(
        label="退勤時刻（参考）", input_formats=["%H:%M"],
        widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
    )
    work_summary = forms.CharField(
        label="本日の業務内容", widget=forms.Textarea(attrs={"rows": 6}),
        help_text="何をどこまで進めたかを、箇条書きで書くと次の人が読みやすくなります。",
    )
    handover = forms.CharField(
        label="引き継ぎ・お願いしたいこと（任意）", required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text="ここに書いた内容は、ホームの「最近の引き継ぎ」に表示され、SJ全員と職員が読めます。",
    )

    def clean_work_date(self):
        work_date = self.cleaned_data["work_date"]
        if work_date > timezone.localdate():
            raise forms.ValidationError("出勤日は今日以前の日付を選んでください。")
        return work_date

    def clean(self):
        cleaned = super().clean()
        day, start, end = (cleaned.get(field) for field in ("work_date", "start_time", "end_time"))
        if day is not None and start is not None and end is not None:
            if end <= start:
                self.add_error("end_time", "退勤時刻は出勤時刻より後にしてください。")
            else:
                zone = timezone.get_default_timezone()
                cleaned["reference_started_at"] = timezone.make_aware(datetime.combine(day, start), zone)
                cleaned["reference_ended_at"] = timezone.make_aware(datetime.combine(day, end), zone)
        return cleaned

    def report_values(self):
        return {field: self.cleaned_data[field] for field in REPORT_FIELD_NAMES}


class ReportSearchForm(forms.Form):
    """日報一覧の検索。すべて任意で、指定した条件をすべて満たす日報を出す。"""

    q = forms.CharField(
        label="言葉", required=False, max_length=100,
        widget=forms.TextInput(attrs={"type": "search", "placeholder": "例：説明会　名簿"}),
        help_text="業務内容と引き継ぎから探します。空白で区切ると、すべての言葉を含む日報を探します。",
    )
    author = RecipientField(label="氏名", required=False, queryset=None, empty_label="全員")
    date_from = forms.DateField(label="出勤日（から）", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="出勤日（まで）", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, show_login_id=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["author"].queryset = get_user_model().objects.filter(
            role_grants__role=RoleGrant.Role.SJ,
        ).order_by("display_name", "login_id", "pk")
        if not show_login_id:
            self.fields["author"].label_from_instance = lambda user: user.display_name

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("date_from"), cleaned.get("date_to")
        if start and end and start > end:
            self.add_error("date_to", "「まで」の日付は「から」の日付以降にしてください。")
        return cleaned

    def is_filtering(self):
        return self.is_bound and self.is_valid() and any(self.cleaned_data.values())

    def apply(self, queryset):
        if not (self.is_bound and self.is_valid()):
            return queryset
        data = self.cleaned_data
        for word in (data.get("q") or "").split():
            queryset = queryset.filter(Q(work_summary__icontains=word) | Q(handover__icontains=word))
        if data.get("author"):
            queryset = queryset.filter(author=data["author"])
        if data.get("date_from"):
            queryset = queryset.filter(work_date__gte=data["date_from"])
        if data.get("date_to"):
            queryset = queryset.filter(work_date__lte=data["date_to"])
        return queryset


class NewReportForm(ReportForm):
    submission_key = forms.UUIDField(widget=forms.HiddenInput)


class CorrectionForm(ReportForm):
    revision_no = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
