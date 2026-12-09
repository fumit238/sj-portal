from dataclasses import dataclass
from functools import wraps

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.db.models import Count, F, Min, Q
from django.utils import timezone

from portal.accounts.models import RoleGrant

from .models import MemberAvailability, Task, TaskAssignment


CLOSED_STATUSES = [Task.Status.DONE, Task.Status.CANCELED]

# 依頼しやすい順。未申告は「要相談」と「受付停止」の間に置く
AVAILABILITY_ORDER = {
    MemberAvailability.Status.AVAILABLE: 0,
    MemberAvailability.Status.DISCUSS: 1,
    None: 2,
    MemberAvailability.Status.PAUSED: 3,
}
AVAILABILITY_STATE = {
    MemberAvailability.Status.AVAILABLE: "state-ok",
    MemberAvailability.Status.DISCUSS: "state-draft",
    MemberAvailability.Status.PAUSED: "state-muted",
    None: "state-muted",
}


def board_roles(user):
    if not user.is_authenticated or not user.is_active:
        return frozenset()
    return frozenset(user.role_grants.values_list("role", flat=True))


def can_read_board(user):
    return bool(board_roles(user) & {RoleGrant.Role.SJ, RoleGrant.Role.STAFF})


def board_member_required(view):
    @login_required
    @wraps(view)
    def guarded(request, *args, **kwargs):
        if not can_read_board(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return guarded


def active_members():
    return get_user_model().objects.filter(
        is_active=True, role_grants__role=RoleGrant.Role.SJ,
    ).order_by("display_name", "email")


@dataclass(frozen=True)
class MemberLoad:
    member: object
    availability: object  # MemberAvailability または None
    next_slot: object     # ShiftSlot または None（次に入っているシフト。勤務希望がそのまま勤務日になる）

    @property
    def status(self):
        return self.availability.status if self.availability else None

    @property
    def status_label(self):
        return self.availability.get_status_display() if self.availability else "未申告"

    @property
    def status_class(self):
        return AVAILABILITY_STATE.get(self.status, "state-muted")

    @property
    def can_take_request(self):
        return self.status != MemberAvailability.Status.PAUSED


def _availability(member):
    try:
        return member.task_availability
    except ObjectDoesNotExist:
        return None


def member_workload(order="ease", today=None):
    """担当状況の一覧。order="ease" は依頼しやすい順、"name" は氏名順。"""
    from portal.shifts.models import ShiftPreference

    today = today or timezone.localdate()
    open_tasks = ~Q(task_links__task__status__in=CLOSED_STATUSES)
    members = list(active_members().select_related("task_availability").annotate(
        primary_count=Count("task_links", filter=open_tasks & Q(
            task_links__role=TaskAssignment.Role.PRIMARY,
        )),
        collaborator_count=Count("task_links", filter=open_tasks & Q(
            task_links__role=TaskAssignment.Role.COLLABORATOR,
        )),
        nearest_due=Min("task_links__task__due_date", filter=open_tasks),
    ))
    preferences = ShiftPreference.objects.filter(
        user__in=members, canceled_at__isnull=True, slot__period__active=True,
        slot__shift_date__gte=today,
    ).select_related("slot__period").order_by("slot__shift_date", "slot__period__sort_order")
    next_slots = {}
    for preference in preferences:
        next_slots.setdefault(preference.user_id, preference.slot)

    rows = [MemberLoad(member, _availability(member), next_slots.get(member.pk)) for member in members]
    if order == "ease":
        rows.sort(key=lambda row: (
            AVAILABILITY_ORDER.get(row.status, 2),
            row.member.primary_count,
            row.member.collaborator_count,
            row.member.display_name,
        ))
    return rows


def home_my_tasks_context(user):
    """SJ のホームに「自分の担当業務」（未完了・期限の近い順）を出す。"""
    if RoleGrant.Role.SJ not in board_roles(user) or user.must_change_password:
        return {}
    mine = (
        Task.objects.filter(assignments__user=user)
        .exclude(status__in=CLOSED_STATUSES)
        .order_by(F("due_date").asc(nulls_last=True), "-updated_at")
        .distinct()
    )
    return {
        "show_my_tasks": True,
        "my_tasks": list(mine[:5]),
        "my_task_count": mine.count(),
        "today": timezone.localdate(),
    }


def home_workload_context(user):
    """職員のホームに「依頼できそうなSJ」を出す。"""
    if RoleGrant.Role.STAFF not in board_roles(user) or user.must_change_password:
        return {}
    rows = [row for row in member_workload() if row.can_take_request]
    return {"show_suggested_members": True, "suggested_members": rows[:5], "suggested_member_total": len(rows)}
