from datetime import datetime, time, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from portal.accounts.team_access import active_recipients
from portal.tasks.access import CLOSED_STATUSES
from portal.tasks.models import Task

from ...models import WorkRequest
from ...services import Kind, Status, enqueue_notification, expire_locked


class Command(BaseCommand):
    help = "Expire unanswered work requests and send deduplicated deadline notices."

    def handle(self, *args, **options):
        now = timezone.now()
        horizon = now + timedelta(hours=24)
        open_requests = WorkRequest.objects.filter(
            status__in=[Status.PENDING, Status.DISCUSSING], reply_due_at__lte=horizon,
        )
        for request_id in open_requests.values_list("pk", flat=True).iterator():
            with transaction.atomic():
                request = open_requests.select_for_update().filter(pk=request_id).first()
                if request is None or expire_locked(request, now):
                    continue
                for recipient_id in (request.requester_id, request.recipient_id):
                    enqueue_notification(Kind.WORK_REPLY_SOON, request.pk, recipient_id, request.reply_due_at.isoformat())

        open_tasks = Task.objects.filter(
            originating_request__isnull=False, due_date__lte=timezone.localdate(horizon),
        ).exclude(status__in=CLOSED_STATUSES)
        for task_id in open_tasks.values_list("pk", flat=True).iterator():
            with transaction.atomic():
                task = open_tasks.select_for_update(of=("self",)).filter(pk=task_id).first()
                if task is None:
                    continue
                deadline = timezone.make_aware(datetime.combine(task.due_date + timedelta(days=1), time.min))
                if deadline > horizon:
                    continue
                kind = Kind.TASK_DUE_LATE if deadline <= now else Kind.TASK_DUE_SOON
                members = active_recipients().filter(task_links__task_id=task.pk).values_list("pk", flat=True)
                recipients = set(members)
                request = task.originating_request
                if request.requester.is_active:
                    recipients.add(request.requester_id)
                for recipient_id in recipients:
                    enqueue_notification(kind, task.pk, recipient_id, task.due_date.isoformat())
        self.stdout.write(self.style.SUCCESS("Work deadlines checked."))
