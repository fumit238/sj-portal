from uuid import uuid4

from django.conf import settings
from django.db import models


class Project(models.Model):
    class Stage(models.TextChoices):
        IDEA = "idea", "構想"
        PREPARING = "preparing", "準備中"
        COMPLETED = "completed", "実施済み"
        CANCELED = "canceled", "中止"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="owned_projects")
    name = models.CharField(max_length=120)
    summary = models.TextField(blank=True)
    stage = models.CharField(max_length=16, choices=Stage, default=Stage.IDEA)
    target_on = models.DateField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "projects"
        ordering = ["-updated_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(stage__in=["idea", "preparing", "completed", "canceled"]),
                name="projects_known_stage",
            ),
        ]

    def __str__(self):
        return self.name


class CalendarEvent(models.Model):
    class State(models.TextChoices):
        TENTATIVE = "tentative", "仮予定"
        CONFIRMED = "confirmed", "確定"
        CANCELED = "canceled", "中止"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="owned_events")
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="calendar_events", null=True, blank=True)
    title = models.CharField(max_length=120)
    location = models.CharField(max_length=120, blank=True)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    all_day = models.BooleanField(default=False)
    state = models.CharField(max_length=16, choices=State, default=State.TENTATIVE)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "calendar_events"
        ordering = ["start_at", "id"]
        indexes = [models.Index(fields=["start_at", "end_at"], name="calendar_events_bounds_idx")]
        constraints = [
            models.CheckConstraint(condition=models.Q(end_at__gt=models.F("start_at")), name="calendar_events_end_after_start"),
            models.CheckConstraint(
                condition=models.Q(state__in=["tentative", "confirmed", "canceled"]), name="calendar_events_known_state",
            ),
        ]
