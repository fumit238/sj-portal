from django import forms
from django.contrib.auth import get_user_model

from .access import active_members
from .models import MemberAvailability, Task, TaskAssignment


TASK_FIELDS = ("title", "project", "description", "status", "next_action", "help_text", "due_date", "estimated_minutes")


class TaskForm(forms.ModelForm):
    primary = forms.ModelChoiceField(queryset=get_user_model().objects.none(), label="主担当")
    collaborators = forms.ModelMultipleChoiceField(
        queryset=get_user_model().objects.none(), required=False,
        label="共同担当", widget=forms.CheckboxSelectMultiple,
    )
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    submission_key = forms.UUIDField(widget=forms.HiddenInput)

    class Meta:
        model = Task
        fields = TASK_FIELDS
        labels = {
            "title": "業務名", "project": "関連する企画", "description": "業務内容", "status": "進捗",
            "next_action": "次にやること", "help_text": "手伝ってほしいこと",
            "due_date": "期限", "estimated_minutes": "所要時間の目安（分）",
        }
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "next_action": forms.Textarea(attrs={"rows": 2}),
            "help_text": forms.Textarea(attrs={"rows": 2}),
            "due_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        }

    def __init__(self, *args, actor, assignments=None, may_assign=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.actor = actor
        self.assignments = assignments or {}
        editing = not self.instance._state.adding

        if editing:
            self.fields.pop("submission_key")
            self.initial["version"] = self.instance.version
            if self.is_bound and self.add_prefix("project") not in self.data:
                self.fields.pop("project")
        else:
            self.fields.pop("version")
        if not (editing and may_assign):
            self.fields.pop("primary")
        if editing and not may_assign:
            self.fields.pop("collaborators")
            return

        user_model = get_user_model()
        eligible = active_members()
        members = user_model.objects.filter(
            pk__in=eligible.values("pk")
        ) | user_model.objects.filter(pk__in=self.assignments)
        members = members.order_by("display_name", "email")
        self.fields["collaborators"].queryset = members.exclude(pk=actor.pk) if not editing else members
        self.fields["collaborators"].label_from_instance = lambda member: member.display_name
        self.initial["collaborators"] = [
            key for key, role in self.assignments.items() if role == TaskAssignment.Role.COLLABORATOR
        ]
        if "primary" in self.fields:
            owner = next((key for key, role in self.assignments.items() if role == TaskAssignment.Role.PRIMARY), None)
            self.initial["primary"] = owner
            self.fields["primary"].queryset = (
                eligible | user_model.objects.filter(pk=owner)
            ).distinct().order_by("display_name", "email")
            self.fields["primary"].label_from_instance = lambda member: member.display_name

    def clean(self):
        cleaned = super().clean()
        primary = cleaned.get("primary", self.actor)
        collaborators = cleaned.get("collaborators")
        if collaborators is not None and primary in collaborators:
            self.add_error("collaborators", "主担当は共同担当から外してください。")
        return cleaned


class AvailabilityForm(forms.ModelForm):
    class Meta:
        model = MemberAvailability
        fields = ("status", "note")
        labels = {"status": "現在の依頼受付", "note": "補足"}
