from uuid import uuid4

from django.conf import settings
from django.db import models


class DailyReport(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    work_date = models.DateField(db_index=True)
    reference_started_at = models.DateTimeField()
    reference_ended_at = models.DateTimeField()
    work_summary = models.TextField()
    handover = models.TextField(blank=True)
    submission_key = models.UUIDField(editable=False)
    revision_no = models.PositiveIntegerField(default=1)
    submitted_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "reports"
        ordering = ["-work_date", "-reference_started_at", "-id"]
        indexes = [models.Index(fields=["author", "work_date"], name="reports_author_work_date")]
        constraints = [
            models.UniqueConstraint(fields=["author", "submission_key"], name="reports_unique_submission"),
            models.CheckConstraint(
                condition=models.Q(reference_ended_at__gt=models.F("reference_started_at")),
                name="reports_reference_end_after_start",
            ),
        ]


class AbsenceDay(models.Model):
    """シフトに入っていたが出勤しなかった日。SJ本人が申告し、日報の「未提出」に数えない。

    勤務希望がそのまま勤務日になる運用のため、休んだ日を区別できるようにする。職員のホームにも表示する。
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="report_absences")
    work_date = models.DateField()
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "report_absences"
        ordering = ["-work_date"]
        constraints = [models.UniqueConstraint(fields=["user", "work_date"], name="report_absences_unique_day")]


class ReportThanks(models.Model):
    """日報への「ありがとう」。読んだ人が押すと、書いた人に通知が届く。"""

    report = models.ForeignKey(DailyReport, on_delete=models.CASCADE, related_name="thanks")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="report_thanks_given")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "report_thanks"
        ordering = ["created_at"]
        constraints = [models.UniqueConstraint(fields=["report", "user"], name="report_thanks_unique_user")]


class ReportRevision(models.Model):
    pk = models.CompositePrimaryKey("report_id", "revision_no")
    report = models.ForeignKey(DailyReport, on_delete=models.PROTECT, related_name="revisions")
    revision_no = models.PositiveIntegerField()
    edited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    edited_at = models.DateTimeField(auto_now_add=True)
    snapshot = models.JSONField()

    class Meta:
        db_table = "report_revisions"
        ordering = ["-revision_no"]
