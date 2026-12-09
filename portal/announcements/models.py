from uuid import uuid4

from django.conf import settings
from django.db import models


class Announcement(models.Model):
    class State(models.TextChoices):
        DRAFT = "draft", "下書き"
        PUBLISHED = "published", "公開済み"
        WITHDRAWN = "withdrawn", "取り下げ済み"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="announcements_authored")
    target_recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name="targeted_announcements",
    )
    title = models.CharField(max_length=120)
    body = models.TextField()
    state = models.CharField(max_length=16, choices=State, default=State.DRAFT)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(null=True, blank=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "announcements"
        ordering = ["-updated_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(state="draft", published_at__isnull=True, withdrawn_at__isnull=True)
                    | models.Q(state="published", published_at__isnull=False, withdrawn_at__isnull=True)
                    | models.Q(state="withdrawn", published_at__isnull=False, withdrawn_at__isnull=False)
                ),
                name="announcements_state_dates",
            ),
        ]


class AnnouncementRecipient(models.Model):
    pk = models.CompositePrimaryKey("announcement_id", "user_id")
    announcement = models.ForeignKey(Announcement, on_delete=models.PROTECT, related_name="recipients")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="announcement_receipts")
    delivered_at = models.DateTimeField()
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "announcement_recipients"
