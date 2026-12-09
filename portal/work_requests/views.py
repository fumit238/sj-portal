from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from portal.accounts.models import RoleGrant
from portal.accounts.team_access import member_required, staff_required
from portal.collaboration.models import Notification
from portal.tasks.access import CLOSED_STATUSES

from .access import readable_requests, visible_requests
from .forms import ActionForm, WorkRequestForm
from .models import WorkRequest
from .services import (
    Action, Kind, Status, accept_locked, expire_locked, notify_other_party,
    record_event, send_locked, transition_locked,
)


@member_required
@require_GET
@never_cache
def index(request, *, role):
    staff = role == RoleGrant.Role.STAFF
    scope = request.GET.get("scope", "mine")
    if not staff or scope not in {"mine", "all"}:
        scope = "mine"
    requests = (readable_requests if scope == "all" else visible_requests)(request.user, role)
    return render(request, "work_requests/index.html", {
        "work_requests": requests.select_related("requester", "recipient"),
        "staff": staff,
        "scope": scope,
    })


def render_detail(request, work_request, role, conflict=""):
    staff = role == RoleGrant.Role.STAFF
    awaiting = work_request.awaiting_reply and not work_request.reply_is_overdue()
    task = work_request.accepted_task
    task_late = bool(task and task.status not in CLOSED_STATUSES and task.due_date and task.due_date < timezone.localdate())
    # 他の職員が出した依頼は閲覧だけ。操作は依頼した職員と宛先のSJだけができる
    can_operate = work_request.requester_id == request.user.pk if staff else work_request.recipient_id == request.user.pk
    return render(request, "work_requests/detail.html", {
        "work_request": work_request,
        "events": work_request.events.select_related("actor"),
        "staff": staff,
        "can_operate": can_operate,
        "draft": work_request.status == Status.DRAFT,
        "awaiting": awaiting,
        "task_late": task_late,
        "conflict": conflict,
    }, status=409 if conflict else 200)


@member_required
@require_GET
@never_cache
def detail(request, request_id, *, role):
    visible = readable_requests(request.user, role).select_related("requester", "recipient", "accepted_task")
    work_request = get_object_or_404(visible, pk=request_id)
    shown_at = timezone.now()
    response = render_detail(request, work_request, role)
    Notification.objects.filter(
        recipient=request.user, kind__startswith="work_request.", target_id=request_id, read_at__isnull=True,
        created_at__lte=shown_at,
    ).update(read_at=shown_at)
    return response


def _initial_recipient(request):
    """担当状況の「依頼する」から来たとき、宛先を選んだ状態にする。"""
    value = request.GET.get("recipient")
    if not value:
        return None
    field = WorkRequestForm().fields["recipient"]
    try:
        return field.clean(value).pk
    except ValidationError:
        return None


@staff_required
@require_http_methods(["GET", "POST"])
def create(request):
    initial = {"submission_key": uuid4()}
    if request.method == "GET":
        recipient = _initial_recipient(request)
        if recipient:
            initial["recipient"] = recipient
    form = WorkRequestForm(request.POST if request.method == "POST" else None, initial=initial)
    if request.method == "POST" and form.is_valid():
        send_now = request.POST.get("action") == "send"
        conflict = ""
        with transaction.atomic():
            draft, created = WorkRequest.objects.get_or_create(
                pk=form.cleaned_data["submission_key"],
                defaults={"requester": request.user, **{field: form.cleaned_data[field] for field in form.Meta.fields}},
            )
            if draft.requester_id != request.user.pk:
                raise PermissionDenied
            if created:
                record_event(draft, request.user, Action.CREATED, previous="")
            if send_now and draft.status == Status.DRAFT:
                draft = WorkRequest.objects.select_for_update().get(pk=draft.pk)
                conflict = send_locked(draft, request.user)
        if conflict:
            # 下書きは保存済み。送れなかった理由を詳細画面で示す
            return render_detail(request, draft, RoleGrant.Role.STAFF, conflict)
        if send_now:
            messages.success(request, f"{draft.recipient.display_name}さんに業務依頼を送りました。")
        elif created:
            messages.success(request, "下書きを保存しました。まだSJには届いていません。内容を確認して「このSJに依頼を送る」を押してください。")
        return redirect("work_requests:detail", request_id=draft.pk)
    return render(request, "work_requests/form.html", {"form": form, "heading": "業務依頼を作成"})


@staff_required
@require_http_methods(["GET", "POST"])
def edit(request, request_id):
    owned = visible_requests(request.user, RoleGrant.Role.STAFF)
    editing = request.method == "POST"
    with transaction.atomic():
        work_request = get_object_or_404(owned.select_for_update() if editing else owned, pk=request_id)
        if editing:
            expire_locked(work_request)
        if work_request.status != Status.DRAFT and (not work_request.awaiting_reply or work_request.reply_is_overdue()):
            return render_detail(request, work_request, RoleGrant.Role.STAFF, "この業務依頼の条件は変更できません。")
        form = WorkRequestForm(request.POST if editing else None, instance=work_request)
        conflict = False
        if editing and form.is_valid():
            if form.cleaned_data["version"] != work_request.version:
                form.add_error(None, "別の画面で更新されています。最新版から確認してください。")
                conflict = True
            else:
                changed = [field for field in form.Meta.fields if field in form.changed_data]
                if changed:
                    work_request.save(update_fields=[*changed, "updated_at"])
                    event = transition_locked(
                        work_request, request.user, Status.PENDING if work_request.sent_at else Status.DRAFT, Action.UPDATED,
                    )
                    if work_request.sent_at:
                        notify_other_party(work_request, request.user, Kind.WORK_REQUEST_UPDATED, event)
                return redirect("work_requests:detail", request_id=work_request.pk)
    return render(request, "work_requests/form.html", {
        "form": form, "work_request": work_request, "heading": "業務依頼の条件を編集",
    }, status=409 if conflict else 200)


STAFF_ACTIONS = {"send", "cancel", "comment"}
SJ_ACTIONS = {"accept", "decline", "discuss", "comment"}
REPLIES = {
    "decline": (Status.DECLINED, Action.DECLINED, Kind.WORK_REQUEST_DECLINED),
    "discuss": (Status.DISCUSSING, Action.DISCUSSED, Kind.WORK_REQUEST_DISCUSS),
}


@member_required
@require_POST
@transaction.atomic
def act(request, request_id, *, role):
    work_request = get_object_or_404(visible_requests(request.user, role).select_for_update(), pk=request_id)
    form = ActionForm(request.POST)
    if not form.is_valid():
        # 以前は装飾のない文字だけの画面だった。ポータルの画面で理由を示す
        return render_detail(request, work_request, role, "操作を受け付けられませんでした。この画面を開き直してから、もう一度操作してください。")
    action = form.cleaned_data["action"]
    if action not in (STAFF_ACTIONS if role == RoleGrant.Role.STAFF else SJ_ACTIONS):
        raise PermissionDenied
    detail_url = ("work_requests:detail", work_request.pk)
    if action == "accept" and work_request.status == Status.ACCEPTED:
        return redirect("tasks:detail", task_id=work_request.accepted_task_id)
    if action == "send" and work_request.status == Status.PENDING and work_request.sent_at:
        return redirect(*detail_url)
    if expire_locked(work_request):
        return render_detail(request, work_request, role, "返答期限を過ぎています。")
    if form.cleaned_data["version"] != work_request.version:
        return render_detail(request, work_request, role, "依頼が更新されています。表示された内容を確認してください。")

    note = form.cleaned_data["note"]
    if action == "send" and work_request.status == Status.DRAFT:
        conflict = send_locked(work_request, request.user)
        if conflict:
            return render_detail(request, work_request, role, conflict)
        messages.success(request, "業務依頼を送りました。")
    elif action == "cancel" and (work_request.awaiting_reply or work_request.status == Status.DRAFT):
        event = transition_locked(work_request, request.user, Status.CANCELED, Action.CANCELED)
        if work_request.sent_at:
            notify_other_party(work_request, request.user, Kind.WORK_REQUEST_CANCELED, event)
        messages.success(request, "業務依頼を取り消しました。")
    elif not work_request.awaiting_reply:
        return render_detail(request, work_request, role, "この業務依頼はすでに処理されています。")
    elif action == "accept":
        task = accept_locked(work_request, request.user)
        if task is None:
            return render_detail(request, work_request, role, "返答期限を過ぎています。")
        messages.success(request, "引き受けた業務を仕事分担表に追加しました。")
        return redirect("tasks:detail", task_id=task.pk)
    elif action in ("discuss", "comment") and not note:
        return render_detail(request, work_request, role, "相談やコメントの内容を入力してください。")
    elif action == "comment" or (action == "discuss" and work_request.status == Status.DISCUSSING):
        event = record_event(work_request, request.user, Action.COMMENT, note=note)
        notify_other_party(work_request, request.user, Kind.WORK_REQUEST_COMMENT, event)
    elif action in REPLIES:
        status, event_type, kind = REPLIES[action]
        event = transition_locked(work_request, request.user, status, event_type, note=note)
        notify_other_party(work_request, request.user, kind, event)
    else:
        return render_detail(request, work_request, role, "現在の状態ではこの操作を行えません。")
    return redirect(*detail_url)
