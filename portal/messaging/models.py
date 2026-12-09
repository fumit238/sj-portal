from uuid import uuid4

from django.conf import settings
from django.db import models


class Conversation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    participant_low = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="message_pairs_low",
    )
    participant_high = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="message_pairs_high",
    )
    last_seq = models.PositiveBigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "conversations"
        ordering = ["-updated_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["participant_low", "participant_high"], name="conversations_unique_pair"),
            models.CheckConstraint(
                condition=models.Q(participant_low__lt=models.F("participant_high")),
                name="conversations_ordered_pair",
            ),
        ]

    def peer_of(self, user):
        return self.participant_high if user.pk == self.participant_low_id else self.participant_low


class ConversationRead(models.Model):
    pk = models.CompositePrimaryKey("conversation_id", "user_id")
    conversation = models.ForeignKey(Conversation, on_delete=models.PROTECT, related_name="read_positions")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="conversation_reads")
    last_read_seq = models.PositiveBigIntegerField(default=0)
    read_at = models.DateTimeField()

    class Meta:
        db_table = "conversation_reads"


class Message(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    conversation = models.ForeignKey(Conversation, on_delete=models.PROTECT, related_name="messages")
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="individual_messages")
    seq = models.PositiveBigIntegerField()
    client_key = models.UUIDField()
    body = models.TextField(blank=True)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "messages"
        ordering = ["seq"]
        constraints = [
            models.UniqueConstraint(fields=["conversation", "seq"], name="messages_unique_sequence"),
            models.UniqueConstraint(fields=["conversation", "sender", "client_key"], name="messages_unique_retry"),
        ]


class MessageAttachment(models.Model):
    message = models.OneToOneField(Message, on_delete=models.PROTECT, primary_key=True, related_name="attachment")
    filename = models.CharField(max_length=255)
    content = models.BinaryField(editable=False)

    class Meta:
        db_table = "message_attachments"
