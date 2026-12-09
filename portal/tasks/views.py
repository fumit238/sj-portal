from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F, Prefetch
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from portal.accounts.models import RoleGrant
from portal.collaboration.models import Notification

from .access import CLOSED_STATUSES, board_member_required, board_roles, member_workload
from .forms import TASK_FIELDS, AvailabilityForm, TaskForm
from .models import MemberAvailability, Task, TaskAssignment
from .services import assignments_for, lock_member, record_update, set_assignments


def _require_sj(user):
    if RoleGrant.Role.SJ not in board_roles(user):
        raise PermissionDenied


def _selection(primary, collaborators):
    return {primary.pk: TaskAssignment.Role.PRIMARY} | {
        person.pk: TaskAssignment.Role.COLLABORATOR for person in collaborators
    }


def _task_with_members():
    return Task.objects.select_related("project").prefetch_related(Prefetch(
        "assignments",
        queryset=TaskAssignment.objects.select_related("user").order_by("user__display_name"),
        to_attr="listed_assignments",
    ))


@board_member_required
@require_http_methods(["GET"])
def board(request):
    scope = request.GET.get("view", "open")
    if scope not in {"open", "all", "mine", "help"}:
        scope = "open"
    tasks = _task_with_members()
    if scope != "all":
        tasks = tasks.exclude(status__in=CLOSED_STATUSES)
    if scope == "mine":
        tasks = tasks.filter(assignments__user=request.user)
    if scope == "help":
        tasks = tasks.exclude(help_text="")
    tasks = tasks.order_by(F("due_date").asc(nulls_last=True), "-updated_at", "-id")
    today = timezone.localdate()
    overdue = {task.pk for task in tasks if task.due_date and task.due_date < today and task.status not in CLOSED_STATUSES}
    return render(request, "tasks/board.html", {
        "tasks": tasks, "scope": scope, "overdue": overdue,
        "can_create": RoleGrant.Role.SJ in board_roles(request.user),
    })


@board_member_required
@require_http_methods(["GET"])
def detail(request, task_id):
    task = get_object_or_404(_task_with_members(), pk=task_id)
    can_edit = RoleGrant.Role.SJ in board_roles(request.user) and any(
        assignment.user_id == request.user.pk for assignment in task.listed_assignments
    )
    shown_at = timezone.now()
    response = render(request, "tasks/detail.html", {
        "task": task, "can_edit": can_edit, "updates": task.updates.select_related("actor", "report"),
        "source_request": _source_request(request.user, task),
        "due_late": bool(task.due_date and task.due_date < timezone.localdate() and task.status not in CLOSED_STATUSES),
    })
    Notification.objects.filter(
        recipient=request.user, target_id=task_id, kind__startswith="task.",
        read_at__isnull=True, created_at__lte=shown_at,
    ).update(read_at=shown_at)
    return response


def _source_request(user, task):
    """業務依頼を引き受けてできた業務なら、その依頼（依頼内容を読める人にだけ。宛先のSJと職員）。"""
    from portal.work_requests.access import readable_requests  # 業務依頼は仕事分担表を使うので、ここで読み込む

    role = RoleGrant.Role.STAFF if RoleGrant.Role.STAFF in board_roles(user) else RoleGrant.Role.SJ
    return readable_requests(user, role).select_related("requester").filter(accepted_task=task).first()


@board_member_required
@require_http_methods(["GET", "POST"])
def create(request):
    _require_sj(request.user)
    form = TaskForm(
        request.POST if request.method == "POST" else None,
        actor=request.user, initial={"submission_key": uuid4(), "project": request.GET.get("project")},
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            actor = lock_member(request.user)
            key = form.cleaned_data["submission_key"]
            existing = Task.objects.filter(pk=key).first()
            if existing is not None:
                if existing.created_by_id != actor.pk:
                    raise PermissionDenied
                return redirect("tasks:detail", task_id=existing.pk)

            task = form.save(commit=False)
            task.id = key
            task.created_by = actor
            task.save(force_insert=True)
            set_assignments(task, {}, _selection(actor, form.cleaned_data["collaborators"]))
            record_update(task, actor, "", list(TASK_FIELDS) + ["assignments"])
        messages.success(request, "業務を登録しました。")
        return redirect("tasks:detail", task_id=task.pk)
    return render(request, "tasks/form.html", {"form": form, "heading": "業務を登録"})


def _edit_form(request, task):
    current = assignments_for(task)
    my_role = current.get(request.user.pk)
    if my_role is None:
        raise PermissionDenied
    can_assign = my_role == TaskAssignment.Role.PRIMARY
    form = TaskForm(
        request.POST if request.method == "POST" else None,
        instance=task, actor=request.user, assignments=current, may_assign=can_assign,
    )
    return form, current, can_assign


@board_member_required
@require_http_methods(["GET", "POST"])
def edit(request, task_id):
    _require_sj(request.user)
    if request.method == "GET":
        task = get_object_or_404(Task, pk=task_id)
        form, _, _ = _edit_form(request, task)
        return render(request, "tasks/form.html", {"form": form, "task": task, "heading": "業務を更新"})

    status = 200
    with transaction.atomic():
        actor = lock_member(request.user)
        task = get_object_or_404(Task.objects.select_for_update(), pk=task_id)
        previous_status = task.status
        before = {field: getattr(task, field) for field in TASK_FIELDS}
        form, current, can_assign = _edit_form(request, task)
        if form.is_valid():
            if form.cleaned_data["version"] != task.version:
                form.add_error(None, "別の画面で更新されました。最新版を開いて内容を確認してください。")
                status = 409
            else:
                changed = [field for field in TASK_FIELDS if before[field] != getattr(task, field)]
                if can_assign:
                    wanted = _selection(form.cleaned_data["primary"], form.cleaned_data["collaborators"])
                    if set_assignments(task, current, wanted):
                        changed.append("assignments")
                if changed:
                    task.version += 1
                    task.save()
                    record_update(task, actor, previous_status, changed)
                messages.success(request, "業務を保存しました。")
                return redirect("tasks:detail", task_id=task.pk)

    return render(request, "tasks/form.html", {
        "form": form, "task": task, "heading": "業務を更新",
    }, status=status)


@board_member_required
@require_http_methods(["GET"])
def workload(request):
    order = request.GET.get("order", "ease")
    if order not in {"ease", "name"}:
        order = "ease"
    roles = board_roles(request.user)
    return render(request, "tasks/workload.html", {
        "rows": member_workload(order=order),
        "order": order,
        "can_declare": RoleGrant.Role.SJ in roles,
        "can_request": RoleGrant.Role.STAFF in roles,
        "paused_status": MemberAvailability.Status.PAUSED,
    })


@board_member_required
@require_http_methods(["GET", "POST"])
def availability(request):
    _require_sj(request.user)
    current = MemberAvailability.objects.filter(user=request.user).first()
    form = AvailabilityForm(request.POST if request.method == "POST" else None, instance=current)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            actor = lock_member(request.user)
            MemberAvailability.objects.update_or_create(user=actor, defaults=form.cleaned_data)
        messages.success(request, "依頼受付状況を更新しました。")
        return redirect("tasks:workload")
    return render(request, "tasks/form.html", {"form": form, "heading": "依頼受付状況を更新"})
