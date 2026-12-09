from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from portal.accounts.team_access import active_recipients
from portal.collaboration.models import AuditEvent, Notification
from portal.tasks.models import Task, TaskAssignment
from portal.tasks.services import lock_member, record_update, set_assignments

from .models import WorkRequest, WorkRequestEvent


Status = WorkRequest.Status
Action = WorkRequestEvent.Action
Kind = Notification.Kind


def enqueue_notification(kind, target_id, recipient_id, key):
    if not get_user_model().objects.filter(pk=recipient_id, is_active=True).exists():
        return
    Notification.objects.get_or_create(
        recipient_id=recipient_id,
        dedupe_key=f"{kind}:{target_id}:{key}",
        defaults={"kind": kind, "target_id": target_id},
    )


def record_event(work_request, actor, action, *, previous=None, note=""):
    event = WorkRequestEvent.objects.create(
        request=work_request, actor=actor, action=action,
        from_status=previous if previous is not None else work_request.status,
        to_status=work_request.status, note=note,
    )
    AuditEvent.objects.create(
        actor=actor, subject_user_id=work_request.recipient_id, action=f"work_request.{action}",
        metadata={
            "request_id": str(work_request.pk), "from_status": event.from_status,
            "status": event.to_status, "version": work_request.version,
        },
    )
    return event


def notify_other_party(work_request, actor, kind, event):
    target = work_request.recipient_id if actor.pk == work_request.requester_id else work_request.requester_id
    enqueue_notification(kind, work_request.pk, target, event.pk)


def transition_locked(work_request, actor, status, action, *, note="", now=None):
    now = now or timezone.now()
    previous = work_request.status
    work_request.status = status
    if status == Status.PENDING and work_request.sent_at is None:
        work_request.sent_at = now
    if status in (Status.ACCEPTED, Status.DECLINED, Status.CANCELED, Status.EXPIRED):
        work_request.resolved_at = now
    work_request.version += 1
    work_request.save(update_fields=["status", "sent_at", "resolved_at", "accepted_task", "version", "updated_at"])
    return record_event(work_request, actor, action, previous=previous, note=note)


def expire_locked(work_request, now=None):
    now = now or timezone.now()
    if not work_request.reply_is_overdue(now):
        return False
    transition_locked(work_request, None, Status.EXPIRED, Action.EXPIRED, now=now)
    for recipient_id in (work_request.requester_id, work_request.recipient_id):
        enqueue_notification(Kind.WORK_REPLY_LATE, work_request.pk, recipient_id, work_request.reply_due_at.isoformat())
    return True


def send_locked(work_request, actor):
    if not active_recipients().select_for_update(of=("self",)).filter(pk=work_request.recipient_id).first():
        return "宛先のアカウントは利用できません。下書きで宛先を選び直してください。"
    if work_request.reply_due_at and work_request.reply_due_at <= timezone.now():
        return "返答期限を過ぎています。下書きで日付を設定し直してください。"
    if work_request.work_due_date and work_request.work_due_date < timezone.localdate():
        return "作業期限を過ぎています。下書きで日付を設定し直してください。"
    event = transition_locked(work_request, actor, Status.PENDING, Action.SENT)
    notify_other_party(work_request, actor, Kind.WORK_REQUEST_SENT, event)
    return ""


def accept_locked(work_request, actor):
    actor = lock_member(actor)
    if actor.must_change_password:
        raise PermissionDenied
    if expire_locked(work_request):
        return None
    task = Task.objects.create(
        created_by=actor, title=work_request.share_title,
        estimated_minutes=work_request.estimated_minutes, due_date=work_request.work_due_date,
    )
    set_assignments(task, {}, {actor.pk: TaskAssignment.Role.PRIMARY})
    record_update(task, actor, "", ["title", "status", "estimated_minutes", "due_date", "assignments"])
    work_request.accepted_task = task
    event = transition_locked(work_request, actor, Status.ACCEPTED, Action.ACCEPTED)
    notify_other_party(work_request, actor, Kind.WORK_REQUEST_ACCEPTED, event)
    return task
