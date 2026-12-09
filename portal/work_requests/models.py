from uuid import uuid4

from django.conf import settings
from django.db import models
from django.utils import timezone


class WorkRequest(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "下書き"
        PENDING = "pending", "返答待ち"
        DISCUSSING = "discussing", "相談中"
        ACCEPTED = "accepted", "受諾済み"
        DECLINED = "declined", "辞退"
        CANCELED = "canceled", "取消"
        EXPIRED = "expired", "期限切れ"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="work_requests_sent")
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="work_requests_received")
    share_title = models.CharField(max_length=120)
    private_detail = models.TextField()
    estimated_minutes = models.PositiveIntegerField(null=True, blank=True)
    reply_due_at = models.DateTimeField(null=True, blank=True)
    work_due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=Status, default=Status.DRAFT)
    accepted_task = models.OneToOneField(
        "tasks.Task", on_delete=models.PROTECT, null=True, blank=True, related_name="originating_request",
    )
    version = models.PositiveIntegerField(default=1)
    sent_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "work_requests"
        ordering = ["-updated_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(requester=models.F("recipient")), name="work_requests_distinct_parties",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status="accepted", accepted_task__isnull=False)
                    | (~models.Q(status="accepted") & models.Q(accepted_task__isnull=True))
                ),
                name="work_requests_task_if_accepted",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["draft", "pending", "discussing", "accepted", "declined", "canceled", "expired"]),
                name="work_requests_known_status",
            ),
        ]
        indexes = [models.Index(fields=["status", "reply_due_at"], name="work_requests_reply_idx")]

    @property
    def awaiting_reply(self):
        return self.status in (self.Status.PENDING, self.Status.DISCUSSING)

    def reply_is_overdue(self, now=None):
        return self.awaiting_reply and self.reply_due_at is not None and self.reply_due_at <= (now or timezone.now())

    @property
    def displayed_status(self):
        return self.Status.EXPIRED.label if self.reply_is_overdue() else self.get_status_display()


class WorkRequestEvent(models.Model):
    class Action(models.TextChoices):
        CREATED = "created", "下書きを作成"
        UPDATED = "updated", "条件を更新"
        SENT = "sent", "依頼を送信"
        COMMENT = "comment", "コメント"
        DISCUSSED = "discussed", "相談を開始"
        ACCEPTED = "accepted", "引き受け"
        DECLINED = "declined", "辞退"
        CANCELED = "canceled", "取消"
        EXPIRED = "expired", "期限切れ"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    request = models.ForeignKey(WorkRequest, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    action = models.CharField(max_length=16, choices=Action)
    from_status = models.CharField(max_length=16, choices=WorkRequest.Status, blank=True)
    to_status = models.CharField(max_length=16, choices=WorkRequest.Status)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "work_request_events"
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["request", "created_at"], name="work_request_event_idx")]
