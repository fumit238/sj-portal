from django.db.models import BigIntegerField, Exists, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce

from portal.accounts.models import RoleGrant
from portal.accounts.team_access import active_recipients

from .models import Conversation, ConversationRead, Message


def visible_conversations(user):
    return Conversation.objects.filter(Q(participant_low=user) | Q(participant_high=user))


def visible_messages(user):
    return Message.objects.filter(conversation__in=visible_conversations(user).order_by())


def conversations_with_unread(user):
    seen = ConversationRead.objects.filter(conversation=OuterRef("pk"), user=user)
    incoming = Message.objects.filter(conversation=OuterRef("pk"), seq__gt=OuterRef("last_seen")).exclude(sender=user)
    return visible_conversations(user).select_related("participant_low", "participant_high").annotate(
        last_seen=Coalesce(
            Subquery(seen.values("last_read_seq")[:1]), Value(0), output_field=BigIntegerField(),
        ),
        has_unread=Exists(incoming),
    )


def can_receive_message(peer, sender_role):
    if not peer.is_active:
        return False
    if sender_role == RoleGrant.Role.STAFF:
        return active_recipients().filter(pk=peer.pk).exists()
    if sender_role == RoleGrant.Role.SJ:
        return peer.role_grants.filter(role=RoleGrant.Role.STAFF).exists()
    return False
