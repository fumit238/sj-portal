from django import forms
from django.forms import BaseFormSet, formset_factory

from portal.tasks.access import CLOSED_STATUSES
from portal.tasks.models import Task


class ProgressForm(forms.Form):
    task_id = forms.UUIDField(widget=forms.HiddenInput)
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    include = forms.BooleanField(required=False, label="この業務の進捗を反映する")
    status = forms.ChoiceField(choices=Task.Status.choices, required=False, label="進捗")
    next_action = forms.CharField(
        required=False, label="次にやること", widget=forms.Textarea(attrs={"rows": 2}),
    )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("include") and not cleaned.get("status") and "status" not in self.errors:
            self.add_error("status", "反映する進捗を選んでください。")
        return cleaned


class ProgressBaseFormSet(BaseFormSet):
    def clean(self):
        if any(self.errors):
            return
        task_ids = [row["task_id"] for row in self.cleaned_data if row.get("include")]
        if len(task_ids) != len(set(task_ids)):
            raise forms.ValidationError("同じ業務は一度だけ選んでください。")

    def selected_updates(self):
        return {row["task_id"]: row for row in self.cleaned_data if row.get("include")}


ProgressFormSet = formset_factory(ProgressForm, formset=ProgressBaseFormSet, extra=0, validate_max=True)


def progress_formset(user, data=None):
    tasks = list(
        Task.objects.filter(assignments__user=user)
        .exclude(status__in=CLOSED_STATUSES)
        .order_by("title", "id")
    )
    initial = [
        {"task_id": task.pk, "version": task.version, "status": task.status, "next_action": task.next_action}
        for task in tasks
    ]
    formset = ProgressFormSet(data, initial=initial, prefix="progress")
    labels = {str(task.pk): task for task in tasks}
    return formset, labels
