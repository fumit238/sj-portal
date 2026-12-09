from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from portal.accounts.team_access import team_role
from portal.collaboration.models import AuditEvent, Notification

from .access import can_receive_message
from .forms import attachment_name
from .models import Conversation, ConversationRead, Message, MessageAttachment


class RecipientUnavailable(Exception):
    pass


def lock_participants(sender, peer_id, *, required_role=None):
    users = get_user_model().objects.select_for_update().filter(pk__in=[sender.pk, peer_id]).order_by("pk")
    locked = {user.pk: user for user in users}
    current = locked.get(sender.pk)
    role = team_role(current) if current is not None else None
    if role is None or current.session_version != sender.session_version or (required_role and role != required_role):
        raise PermissionDenied
    peer = locked.get(peer_id)
    if peer is None or not can_receive_message(peer, role):
        raise RecipientUnavailable
    return peer


def append_message(conversation, sender, peer, *, client_key, body, attachment):
    existing = Message.objects.filter(conversation=conversation, sender=sender, client_key=client_key).first()
    if existing is not None:
        return existing
    conversation.last_seq += 1
    conversation.save(update_fields=["last_seq", "updated_at"])
    message = Message.objects.create(
        conversation=conversation, sender=sender, seq=conversation.last_seq, client_key=client_key, body=body,
    )
    if attachment is not None:
        MessageAttachment.objects.create(message=message, filename=attachment_name(attachment), content=attachment.read())
    kind = Notification.Kind.MESSAGE_RECEIVED
    Notification.objects.create(
        recipient=peer, kind=kind, target_id=message.pk, dedupe_key=f"{kind}:{message.pk}",
    )
    AuditEvent.objects.create(
        actor=sender, subject_user=peer, action="message.sent",
        metadata={"conversation_id": str(conversation.pk), "message_id": str(message.pk), "has_attachment": attachment is not None},
    )
    return message


@transaction.atomic
def start_message(sender, recipient, **data):
    # 職員→SJ、SJ→職員のどちらからでも会話を始められる（宛先の可否は can_receive_message で判定）
    peer = lock_participants(sender, recipient.pk)
    low, high = sorted((sender.pk, peer.pk))
    conversation, _ = Conversation.objects.select_for_update().get_or_create(
        participant_low_id=low, participant_high_id=high,
    )
    return append_message(conversation, sender, peer, **data)


@transaction.atomic
def reply_message(conversation, sender, **data):
    if sender.pk not in (conversation.participant_low_id, conversation.participant_high_id):
        raise PermissionDenied
    peer = lock_participants(sender, conversation.peer_of(sender).pk)
    locked = Conversation.objects.select_for_update().get(pk=conversation.pk)
    return append_message(locked, sender, peer, **data)


@transaction.atomic
def mark_conversation_read(conversation, user, shown_seq):
    now = timezone.now()
    position, created = ConversationRead.objects.get_or_create(
        conversation=conversation, user=user, defaults={"last_read_seq": shown_seq, "read_at": now},
    )
    if not created:
        ConversationRead.objects.filter(pk=position.pk, last_read_seq__lt=shown_seq).update(
            last_read_seq=shown_seq, read_at=now,
        )
    seen = Message.objects.filter(conversation=conversation, seq__lte=shown_seq).order_by()
    Notification.objects.filter(
        recipient=user, kind=Notification.Kind.MESSAGE_RECEIVED,
        target_id__in=seen.values("pk"), read_at__isnull=True,
    ).update(read_at=now)
