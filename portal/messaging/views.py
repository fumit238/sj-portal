from uuid import uuid4

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import content_disposition_header
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from portal.accounts.models import RoleGrant
from portal.accounts.team_access import member_required

from .access import can_receive_message, conversations_with_unread, visible_conversations
from .forms import MessageForm, StartForm
from .models import MessageAttachment
from .services import RecipientUnavailable, mark_conversation_read, reply_message, start_message


@member_required
@require_GET
@never_cache
def index(request, *, role):
    conversations = conversations_with_unread(request.user)
    return render(request, "messaging/index.html", {
        "rows": [(item, item.peer_of(request.user)) for item in conversations],
        "can_start": True,
        "staff": role == RoleGrant.Role.STAFF,
    })


@member_required
@require_http_methods(["GET", "POST"])
@never_cache
def start(request, *, role):
    """新しい会話を始める。職員は SJ に、SJ は職員に送れる。"""
    form = StartForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        initial={"client_key": uuid4()},
        sender_role=role,
    )
    if request.method == "POST" and form.is_valid():
        try:
            message = start_message(request.user, **form.cleaned_data)
        except RecipientUnavailable:
            form.add_error("recipient", "この宛先には送信できません。宛先を選び直してください。")
        else:
            messages.success(request, "メッセージを送りました。")
            return redirect("messaging:detail", conversation_id=message.conversation_id)
    return render(request, "messaging/start.html", {"form": form, "staff": role == RoleGrant.Role.STAFF})


@member_required
@require_http_methods(["GET", "POST"])
@never_cache
def detail(request, conversation_id, *, role):
    conversations = visible_conversations(request.user).select_related("participant_low", "participant_high")
    conversation = get_object_or_404(conversations, pk=conversation_id)
    peer = conversation.peer_of(request.user)
    can_reply = can_receive_message(peer, role)

    form = MessageForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        initial={"client_key": uuid4()},
    )
    if request.method == "POST" and form.is_valid() and can_reply:
        try:
            reply_message(conversation, request.user, **form.cleaned_data)
        except RecipientUnavailable:
            can_reply = False
        else:
            messages.success(request, "返信を送りました。")
            return redirect("messaging:detail", conversation_id=conversation.pk)

    conversation_messages = list(conversation.messages.select_related("sender", "attachment").defer("attachment__content"))
    response = render(request, "messaging/detail.html", {
        "conversation": conversation, "peer": peer, "conversation_messages": conversation_messages,
        "form": form, "can_reply": can_reply,
    }, status=409 if request.method == "POST" and not can_reply else 200)
    if request.method == "GET" and conversation_messages:
        mark_conversation_read(conversation, request.user, conversation_messages[-1].seq)
    return response


@member_required
@require_GET
@never_cache
def download(request, conversation_id, message_id, *, role):
    attachment = get_object_or_404(
        MessageAttachment.objects.filter(
            message__conversation__in=visible_conversations(request.user),
            message__conversation_id=conversation_id,
        ),
        message_id=message_id,
    )
    response = HttpResponse(bytes(attachment.content), content_type="application/octet-stream")
    response.headers["Content-Disposition"] = content_disposition_header(True, attachment.filename)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
