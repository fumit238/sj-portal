from django.db import transaction
from django.utils import timezone

from portal.collaboration.models import AuditEvent, Notification

from .access import active_recipients, announcement_notifications, published_receipts
from .models import Announcement, AnnouncementRecipient


def record_event(announcement, action, **fields):
    AuditEvent.objects.create(
        actor=announcement.author,
        action=action,
        metadata={"announcement_id": str(announcement.pk), "version": announcement.version, **fields},
    )


class RecipientUnavailable(Exception):
    pass


def publish_locked(announcement):
    eligible = active_recipients().order_by()
    if announcement.target_recipient_id is None:
        recipients = list(eligible.values_list("pk", flat=True))
    else:
        target = eligible.select_for_update(of=("self",)).filter(pk=announcement.target_recipient_id).first()
        if target is None:
            raise RecipientUnavailable
        recipients = [target.pk]
    now = timezone.now()
    announcement.state = Announcement.State.PUBLISHED
    announcement.published_at = now
    announcement.version += 1
    announcement.save(update_fields=["state", "published_at", "version", "updated_at"])

    AnnouncementRecipient.objects.bulk_create([
        AnnouncementRecipient(announcement=announcement, user_id=user_id, delivered_at=now)
        for user_id in recipients
    ])
    kind = Notification.Kind.ANNOUNCEMENT_PUBLISHED
    Notification.objects.bulk_create([
        Notification(recipient_id=user_id, kind=kind, target_id=announcement.pk, dedupe_key=f"{kind}:{announcement.pk}")
        for user_id in recipients
    ])
    record_event(announcement, "announcement.published", recipient_count=len(recipients))


@transaction.atomic
def record_view(user, announcement_id):
    now = timezone.now()
    published_receipts(user).filter(announcement_id=announcement_id, read_at__isnull=True).update(read_at=now)
    announcement_notifications(user).filter(target_id=announcement_id, read_at__isnull=True).update(read_at=now)
