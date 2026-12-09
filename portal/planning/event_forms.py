from datetime import datetime, time, timedelta

from django import forms
from django.utils import timezone

from .models import CalendarEvent


class CalendarEventForm(forms.ModelForm):
    start_date = forms.DateField(
        label="開始日", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        error_messages={"required": "開始日を入力してください。", "invalid": "有効な開始日を入力してください。"},
    )
    end_date = forms.DateField(
        label="終了日", required=False, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        help_text="空欄の場合は、開始日と同じ日になります。",
    )
    start_time = forms.TimeField(
        label="開始時刻", required=False, widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
    )
    end_time = forms.TimeField(
        label="終了時刻", required=False, widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
    )
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    submission_key = forms.UUIDField(widget=forms.HiddenInput)
    field_order = ["title", "state", "project", "location", "all_day", "start_date", "start_time", "end_date", "end_time"]

    class Meta:
        model = CalendarEvent
        fields = ("title", "location", "project", "state", "all_day", "start_date", "start_time", "end_date", "end_time")
        labels = {"title": "イベント名", "location": "場所", "project": "関連する企画", "state": "状態", "all_day": "終日"}
        error_messages = {"title": {"required": "イベント名を入力してください。"}}
        help_texts = {"all_day": "終日の予定は、時刻欄を空欄のまま登録できます。"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance._state.adding:
            self.fields.pop("version")
            return

        self.fields.pop("submission_key")
        start = timezone.localtime(self.instance.start_at)
        end = timezone.localtime(self.instance.end_at)
        self.initial.update(version=self.instance.version, start_date=start.date())
        if self.instance.all_day:
            self.initial["end_date"] = end.date() - timedelta(days=1)
        else:
            self.initial.update(start_time=start.time(), end_date=end.date(), end_time=end.time())

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        start_date = data["start_date"]
        end_date = data["end_date"] or start_date
        if not (2 <= start_date.year <= 9998 and 2 <= end_date.year <= 9998):
            self.add_error("start_date", "表示できる範囲の日付を選んでください。")
            return data

        if data["all_day"]:
            start = datetime.combine(start_date, time.min)
            end = datetime.combine(end_date + timedelta(days=1), time.min)
        else:
            if data["start_time"] is None:
                self.add_error("start_time", "開始時刻を入力してください。")
            if data["end_time"] is None:
                self.add_error("end_time", "終了時刻を入力してください。")
            if self.errors:
                return data
            start = datetime.combine(start_date, data["start_time"])
            end = datetime.combine(end_date, data["end_time"])

        if end <= start:
            self.add_error("end_date", "終了日時は開始日時より後にしてください。")
            return data
        data.update(start_at=timezone.make_aware(start), end_at=timezone.make_aware(end))
        return data
