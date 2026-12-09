from django.db.models.signals import post_save
from django.dispatch import receiver

from portal.collaboration.models import Notification
from portal.tasks.models import Task, TaskUpdate

from .models import WorkRequest
from .services import enqueue_notification


@receiver(post_save, sender=TaskUpdate, dispatch_uid="work_requests.notify_progress")
def notify_progress(sender, instance, created, raw, **kwargs):
    if not created or raw or instance.previous_status == instance.new_status:
        return
    kinds = {
        Task.Status.WAITING: Notification.Kind.WORK_TASK_WAITING,
        Task.Status.DONE: Notification.Kind.WORK_TASK_DONE,
        Task.Status.CANCELED: Notification.Kind.WORK_TASK_CANCELED,
    }
    kind = kinds.get(instance.new_status)
    if kind is None:
        return
    request = WorkRequest.objects.filter(accepted_task_id=instance.task_id).values("id", "requester_id").first()
    if request is not None and request["requester_id"] != instance.actor_id:
        enqueue_notification(kind, request["id"], request["requester_id"], instance.pk)
