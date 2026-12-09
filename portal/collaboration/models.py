from uuid import uuid4

from django.conf import settings
from django.db import models


class AuditEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", blank=True, null=True
    )
    subject_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", blank=True, null=True
    )
    action = models.CharField(max_length=60)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "audit_events"
        ordering = ["-created_at", "-id"]


class Notification(models.Model):
    class Kind(models.TextChoices):
        ANNOUNCEMENT_PUBLISHED = "announcement.published", "お知らせの公開"
        MESSAGE_RECEIVED = "message.received", "新着メッセージ"
        WORK_REQUEST_SENT = "work_request.sent", "新しい業務依頼"
        WORK_REQUEST_UPDATED = "work_request.updated", "依頼条件を更新"
        WORK_REQUEST_COMMENT = "work_request.comment", "依頼へのコメント"
        WORK_REQUEST_DISCUSS = "work_request.discuss", "業務依頼の相談"
        WORK_REQUEST_ACCEPTED = "work_request.accepted", "業務依頼を受諾"
        WORK_REQUEST_DECLINED = "work_request.declined", "業務依頼を辞退"
        WORK_REQUEST_CANCELED = "work_request.canceled", "業務依頼を取消"
        WORK_REPLY_SOON = "work_request.reply_soon", "返答期限が近づいています"
        WORK_REPLY_LATE = "work_request.reply_late", "業務依頼の返答期限切れ"
        WORK_TASK_WAITING = "work_request.task_waiting", "担当業務が確認待ち"
        WORK_TASK_DONE = "work_request.task_done", "担当業務が完了"
        WORK_TASK_CANCELED = "work_request.task_canceled", "担当業務を中止"
        TASK_DUE_SOON = "task.due_soon", "作業期限が近づいています"
        TASK_DUE_LATE = "task.due_late", "作業期限を超過"
        ACCOUNT_LOCKED = "account.locked", "ログインできなくなりました"
        REPORT_THANKED = "report.thanked", "日報に「ありがとう」が届きました"
        SHIFT_DEADLINE = "shift.deadline", "勤務希望の締切が近づいています"
        SHIFT_CHANGED = "shift.changed", "職員が勤務希望を変更しました"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="portal_notifications")
    kind = models.CharField(max_length=40, choices=Kind)
    target_id = models.UUIDField()
    dedupe_key = models.CharField(max_length=180)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    @property
    def links_to_work_request(self):
        return self.kind.startswith("work_request.")

    @property
    def links_to_task(self):
        return self.kind.startswith("task.")

    @property
    def links_to_account(self):
        return self.kind == self.Kind.ACCOUNT_LOCKED

    @property
    def links_to_shift(self):
        return self.kind.startswith("shift.")

    @property
    def shift_month(self):
        """dedupe_key（例：shift.deadline:2026-12 / shift.changed:2026-12:...）から対象の月を取り出す。"""
        parts = self.dedupe_key.split(":")
        return parts[1] if len(parts) > 1 else ""

    @property
    def links_to_report(self):
        return self.kind == self.Kind.REPORT_THANKED

    @property
    def links_to_message(self):
        return self.kind == self.Kind.MESSAGE_RECEIVED

    class Meta:
        db_table = "notifications"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["recipient", "dedupe_key"], name="notifications_unique_delivery"),
        ]
        indexes = [
            models.Index(fields=["recipient", "read_at", "-created_at"], name="notifications_recipient_idx"),
        ]
