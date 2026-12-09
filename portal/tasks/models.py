from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q


class Task(models.Model):
    class Status(models.TextChoices):
        NOT_STARTED = "not_started", "未着手"
        IN_PROGRESS = "in_progress", "進行中"
        WAITING = "waiting", "確認待ち"
        DONE = "done", "完了"
        CANCELED = "canceled", "中止"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    title = models.CharField(max_length=120)
    project = models.ForeignKey(
        "planning.Project", on_delete=models.PROTECT, related_name="tasks", null=True, blank=True,
    )
    description = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=Status, default=Status.NOT_STARTED)
    next_action = models.TextField(blank=True)
    help_text = models.TextField(blank=True)
    due_date = models.DateField(null=True, blank=True)
    estimated_minutes = models.PositiveIntegerField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "tasks"
        ordering = ["-updated_at", "-id"]
        indexes = [models.Index(fields=["status", "due_date"], name="tasks_status_due_idx")]


class TaskAssignment(models.Model):
    class Role(models.TextChoices):
        PRIMARY = "primary", "主担当"
        COLLABORATOR = "collaborator", "共同担当"

    pk = models.CompositePrimaryKey("task_id", "user_id")
    task = models.ForeignKey(Task, on_delete=models.PROTECT, related_name="assignments")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="task_links")
    role = models.CharField(max_length=16, choices=Role)
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "task_assignments"
        constraints = [
            models.UniqueConstraint(
                fields=["task"], condition=Q(role="primary"), name="tasks_one_primary",
            ),
        ]


class TaskUpdate(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    task = models.ForeignKey(Task, on_delete=models.PROTECT, related_name="updates")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    report = models.ForeignKey(
        "reports.DailyReport", on_delete=models.PROTECT, related_name="task_updates",
        null=True, blank=True,
    )
    previous_status = models.CharField(max_length=16, choices=Task.Status, blank=True)
    new_status = models.CharField(max_length=16, choices=Task.Status)
    next_action = models.TextField(blank=True)
    changed_fields = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "task_updates"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["report", "task"], name="task_updates_one_per_report"),
        ]


class MemberAvailability(models.Model):
    class Status(models.TextChoices):
        AVAILABLE = "available", "依頼可"
        DISCUSS = "discuss", "要相談"
        PAUSED = "paused", "受付停止"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, primary_key=True,
        related_name="task_availability",
    )
    status = models.CharField(max_length=16, choices=Status)
    note = models.CharField(max_length=200, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "member_availability"
