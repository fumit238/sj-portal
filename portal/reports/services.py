from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from portal.accounts.models import RoleGrant
from portal.collaboration.models import AuditEvent
from portal.tasks.services import apply_report_updates, lock_report_updates

from .models import DailyReport, ReportRevision


class ReportConflict(Exception):
    pass


class OverlappingReport(Exception):
    pass


def _lock_member(actor):
    user = get_user_model().objects.select_for_update().get(pk=actor.pk)
    if not user.is_active or not user.role_grants.filter(role=RoleGrant.Role.SJ).exists():
        raise PermissionDenied
    return user


def _check_overlap(user, values, exclude=None):
    reports = DailyReport.objects.filter(
        author=user,
        work_date=values["work_date"],
        reference_started_at__lt=values["reference_ended_at"],
        reference_ended_at__gt=values["reference_started_at"],
    )
    if exclude is not None:
        reports = reports.exclude(pk=exclude)
    if reports.exists():
        raise OverlappingReport


def _record_revision(report, editor, is_creation, changed_fields=()):
    ReportRevision.objects.create(
        report=report, revision_no=report.revision_no, edited_by=editor,
        snapshot={
            "work_date": report.work_date.isoformat(),
            "start_time": timezone.localtime(report.reference_started_at).strftime("%H:%M"),
            "end_time": timezone.localtime(report.reference_ended_at).strftime("%H:%M"),
            "work_summary": report.work_summary,
            "handover": report.handover,
        },
    )
    AuditEvent.objects.create(
        actor=editor, subject_user=report.author,
        action="report.created" if is_creation else "report.corrected",
        metadata={
            "report_id": str(report.pk), "revision_no": report.revision_no,
            "changed_fields": list(changed_fields),
        },
    )


@transaction.atomic
def create_report(actor, key, values, *, progress=None):
    user = _lock_member(actor)
    previous = DailyReport.objects.filter(author=user, submission_key=key).first()
    if previous is not None:
        return previous
    _check_overlap(user, values)
    locked_updates = lock_report_updates(user, progress)
    report = DailyReport.objects.create(author=user, submission_key=key, **values)
    _record_revision(report, user, is_creation=True)
    apply_report_updates(user, report, locked_updates)
    return report


@transaction.atomic
def correct_report(actor, report_id, expected_revision, values):
    user = _lock_member(actor)
    report = get_object_or_404(DailyReport.objects.select_for_update(), pk=report_id, author=user)
    changed = [field for field, value in values.items() if getattr(report, field) != value]
    if not changed:
        return report
    if report.revision_no != expected_revision:
        raise ReportConflict

    _check_overlap(user, values, exclude=report.pk)
    for field in changed:
        setattr(report, field, values[field])
    report.revision_no += 1
    report.save(update_fields=[*changed, "revision_no", "updated_at"])
    _record_revision(report, user, is_creation=False, changed_fields=changed)
    return report
