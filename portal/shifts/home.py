"""ホーム画面の「今日のシフト」と「勤務希望の締切」。"""

from calendar import monthrange
from datetime import date
from itertools import groupby

from django.conf import settings
from django.utils import timezone

from portal.accounts.models import RoleGrant
from portal.accounts.team_access import team_role

from .schedule import month_label, month_value, neighbor, parse_month, saved_selection, shared_preferences

SOON_DAYS = 3


def home_today_shift_context(user):
    if team_role(user) is None:
        return {}
    today = timezone.localdate()
    rows = shared_preferences(today, today, today).order_by(
        "slot__period__sort_order", "slot_id", "user__display_name", "user_id",
    )
    periods = []
    working_today = False
    for _slot_id, group in groupby(rows, key=lambda row: row.slot_id):
        members = list(group)
        names = [row.user.display_name for row in members]
        working_today = working_today or any(row.user_id == user.pk for row in members)
        periods.append({"label": members[0].slot.period.label, "names": names})
    return {
        "show_today_shift": True,
        "today_shift": periods,
        "working_today": working_today,
    }


def deadline_for(month):
    """その月の勤務希望の締切。前月の PORTAL_SHIFT_DEADLINE_DAY 日（月末を超える日は月末）。"""
    previous = neighbor(month, -1) or month
    day = min(int(getattr(settings, "PORTAL_SHIFT_DEADLINE_DAY", 25)), monthrange(previous.year, previous.month)[1])
    return date(previous.year, previous.month, day)


def deadline_state(month, status, today=None):
    """締切の状態：'overdue'（未入力のまま締切を過ぎた）・'soon'（未入力で締切まで3日以内）・''"""
    today = today or timezone.localdate()
    if status != "未入力":
        return ""
    remaining = (deadline_for(month) - today).days
    if remaining < 0:
        return "overdue"
    return "soon" if remaining <= SOON_DAYS else ""


def home_shift_deadline_context(user):
    role = team_role(user)
    if role is None:
        return {}
    today = timezone.localdate()
    target = neighbor(parse_month(None), 1)
    if target is None:
        return {}
    context = {
        "shift_deadline": deadline_for(target),
        "shift_deadline_month": month_label(target),
        "shift_deadline_value": month_value(target),
        "shift_deadline_passed": today > deadline_for(target),
    }
    if role == RoleGrant.Role.STAFF:
        from portal.tasks.access import active_members  # 循環 import を避ける

        missing = [member.display_name for member in active_members() if saved_selection(member, target).status == "未入力"]
        context.update(show_shift_deadline_staff=True, shift_missing_members=missing)
    else:
        status = saved_selection(user, target).status
        context.update(show_shift_deadline=True, shift_deadline_state=deadline_state(target, status, today))
    return context


def ensure_shift_deadline_notice(user):
    """来月分が未入力のまま締切が近いとき、右上の通知でも一度だけ知らせる。"""
    from portal.collaboration.models import Notification  # 循環 import を避ける

    from .schedule import can_edit_preferences, saved_selection

    if not can_edit_preferences(user):
        return
    target = neighbor(parse_month(None), 1)
    if target is None or deadline_state(target, saved_selection(user, target).status) != "soon":
        return
    Notification.objects.get_or_create(
        recipient=user, dedupe_key=f"shift.deadline:{month_value(target)}",
        defaults={"kind": Notification.Kind.SHIFT_DEADLINE, "target_id": user.pk},
    )
