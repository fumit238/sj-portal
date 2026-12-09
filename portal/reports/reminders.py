"""日報の書き忘れ防止。

シフト（勤務希望）に入っていた日で、その日の日報がまだないものを「未提出」とする。
ただし、SJ本人が「出勤しなかった」と申告した日（AbsenceDay）は数えない。
対象は直近 LOOKBACK_DAYS 日から昨日まで（当日はまだ勤務中のことがあるため含めない）。
"""

from collections import defaultdict
from datetime import timedelta

from django.utils import timezone

from portal.accounts.models import RoleGrant
from portal.shifts.models import ShiftPreference

from .access import report_roles
from .models import AbsenceDay, DailyReport


LOOKBACK_DAYS = 14


def _window(today):
    return today - timedelta(days=LOOKBACK_DAYS), today


def _shift_days(start, end, **filters):
    return ShiftPreference.objects.filter(
        canceled_at__isnull=True, slot__period__active=True,
        slot__shift_date__gte=start, slot__shift_date__lt=end, **filters,
    )


def missing_report_dates(user, today=None):
    start, end = _window(today or timezone.localdate())
    worked = set(_shift_days(start, end, user=user).values_list("slot__shift_date", flat=True))
    reported = set(DailyReport.objects.filter(author=user, work_date__in=worked).values_list("work_date", flat=True))
    absent = set(AbsenceDay.objects.filter(user=user, work_date__in=worked).values_list("work_date", flat=True))
    return sorted(worked - reported - absent, reverse=True)


def _by_user(rows):
    grouped = defaultdict(set)
    for user_id, day in rows:
        grouped[user_id].add(day)
    return grouped


def team_missing_reports(today=None):
    """利用中の SJ ごとの未提出日。[(氏名, [日付…]), …]（未提出の多い順）"""
    start, end = _window(today or timezone.localdate())
    worked = defaultdict(set)
    names = {}
    rows = _shift_days(start, end, user__is_active=True, user__role_grants__role=RoleGrant.Role.SJ).values_list(
        "user_id", "user__display_name", "slot__shift_date",
    )
    for user_id, name, day in rows:
        worked[user_id].add(day)
        names[user_id] = name
    reported = _by_user(DailyReport.objects.filter(
        author_id__in=worked, work_date__gte=start, work_date__lt=end,
    ).values_list("author_id", "work_date"))
    absent = _by_user(AbsenceDay.objects.filter(
        user_id__in=worked, work_date__gte=start, work_date__lt=end,
    ).values_list("user_id", "work_date"))
    result = []
    for user_id, days in worked.items():
        missing = days - reported[user_id] - absent[user_id]
        if missing:
            result.append((names[user_id], sorted(missing, reverse=True)))
    return sorted(result, key=lambda row: (-len(row[1]), row[0]))


def team_absences(today=None):
    """直近の「出勤しなかった」と申告された日。[(氏名, [日付…]), …]（職員のホームで確認する）"""
    start, end = _window(today or timezone.localdate())
    grouped = defaultdict(list)
    for name, day in AbsenceDay.objects.filter(
        work_date__gte=start, work_date__lt=end, user__is_active=True,
    ).order_by("user__display_name", "-work_date").values_list("user__display_name", "work_date"):
        grouped[name].append(day)
    return list(grouped.items())


def record_absence(user, day, today=None):
    """未提出として表示されている日だけ「出勤しなかった日」にできる。できたら True。"""
    if day not in missing_report_dates(user, today):
        return False
    AbsenceDay.objects.get_or_create(user=user, work_date=day)
    return True


def home_report_reminder_context(user):
    roles = report_roles(user)
    if getattr(user, "must_change_password", False):
        return {}
    if RoleGrant.Role.SJ in roles:
        return {"show_missing_reports": True, "missing_reports": missing_report_dates(user)}
    if RoleGrant.Role.STAFF in roles:
        return {"show_team_missing_reports": True, "team_missing_reports": team_missing_reports(),
                "team_absences": team_absences(), "report_lookback_days": LOOKBACK_DAYS}
    return {}
