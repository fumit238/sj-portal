import calendar
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import re

from django.db.models import Q
from django.http import Http404
from django.utils import timezone

from portal.accounts.models import RoleGrant

from .models import ShiftMonthResponse, ShiftPreference


@dataclass(frozen=True)
class MonthSelection:
    picks: frozenset[str]
    no_preference: bool

    @property
    def status(self):
        if self.picks:
            return "入力済み"
        return "勤務希望なし" if self.no_preference else "未入力"

    @property
    def token(self):
        snapshot = f"{int(self.no_preference)}:" + ",".join(sorted(self.picks))
        return sha256(snapshot.encode("ascii")).hexdigest()


def can_edit_preferences(user):
    return user.is_authenticated and user.is_active and user.role_grants.filter(
        role=RoleGrant.Role.SJ
    ).exists()


def parse_month(value):
    if value is None:
        return timezone.localdate().replace(day=1)
    if re.fullmatch(r"\d{4}-\d{2}", value):
        try:
            return date.fromisoformat(value + "-01")
        except ValueError:
            pass
    raise Http404("有効な年月を指定してください。")


def month_label(month):
    return f"{month.year}年{month.month}月"


def month_value(month):
    return month.isoformat()[:7]


def neighbor(month, offset):
    position = (month.year - 1) * 12 + month.month - 1 + offset
    if 0 <= position < 9999 * 12:
        year, number = divmod(position, 12)
        return date(year + 1, number + 1, 1)
    return None


def month_preferences(month):
    last = month.replace(day=calendar.monthrange(month.year, month.month)[1])
    return ShiftPreference.objects.filter(slot__shift_date__range=(month, last))


def shared_preferences(first, last, today):
    return (
        ShiftPreference.objects.filter(
            slot__shift_date__range=(first, last), canceled_at__isnull=True, slot__period__active=True,
        )
        .filter(Q(user__is_active=True) | Q(slot__shift_date__lt=today))
        .select_related("slot__period", "user")
    )


def preference_key(day, code):
    return f"{day.isoformat()}:{code}"


def saved_selection(user, month):
    slots = month_preferences(month).filter(user=user, canceled_at__isnull=True).values_list(
        "slot__shift_date", "slot__period__code"
    )
    return MonthSelection(
        frozenset(preference_key(day, code) for day, code in slots),
        ShiftMonthResponse.objects.filter(user=user, month_start=month).exists(),
    )


def home_shift_statuses(user):
    if not can_edit_preferences(user):
        return []
    current = parse_month(None)
    return [
        {
            "month": month_value(month),
            "label": month_label(month),
            "status": saved_selection(user, month).status,
        }
        for month in (current, neighbor(current, 1))
        if month is not None
    ]


def weeks_for_month(month):
    for week in calendar.Calendar().monthdayscalendar(month.year, month.month):
        dates = [month.replace(day=day) if day else None for day in week[:5]]
        if any(dates):
            yield tuple(zip(dates, "月火水木金", strict=True))


def selectable_slots(month, periods):
    return {
        preference_key(day, period.code): (day, period)
        for week in weeks_for_month(month)
        for day, _ in week
        if day is not None
        for period in periods
    }
