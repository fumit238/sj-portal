from django import forms

from .models import Project


class ProjectForm(forms.ModelForm):
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    submission_key = forms.UUIDField(widget=forms.HiddenInput)

    class Meta:
        model = Project
        fields = ("name", "summary", "stage", "target_on")
        labels = {
            "name": "企画名", "summary": "目的・概要", "stage": "段階", "target_on": "実施予定日",
        }
        widgets = {
            "summary": forms.Textarea(attrs={"rows": 4}),
            "target_on": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance._state.adding:
            self.fields.pop("version")
        else:
            self.fields.pop("submission_key")
            self.initial["version"] = self.instance.version
