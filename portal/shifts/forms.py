from django import forms


class MonthPreferencesForm(forms.Form):
    version = forms.RegexField(r"^[0-9a-f]{64}$", widget=forms.HiddenInput)
    slots = forms.MultipleChoiceField(required=False)
    no_preference = forms.BooleanField(required=False, label="この月は勤務希望なし")

    def __init__(self, *args, available, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["slots"].choices = [(key, key) for key in available]
        self.fields["slots"].error_messages["invalid_choice"] = "選択できない勤務枠があります。"

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("no_preference") and cleaned.get("slots"):
            self.add_error("no_preference", "勤務希望なしを選ぶ場合は、枠のチェックを外してください。")
        return cleaned
