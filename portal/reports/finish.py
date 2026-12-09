"""日報を出したあとの「お疲れさまでした」の表示。

仕事の終わりに日報を書くので、最後に少しほっとできる画面にする。
今日の勤務時間・今月の日報の数・届いた「ありがとう」・次のシフトをまとめて見せる。
"""

from django.utils import timezone

from portal.shifts.models import ShiftPreference

from .models import DailyReport, ReportThanks

def _season_note(now):
    # 札幌の冬（11月〜3月）は帰り道の足もとに気をつけてもらう
    if now.month in (11, 12, 1, 2, 3):
        return "外は冷えています。凍った道に気をつけて帰ってくださいね。"
    if now.hour >= 18:
        return "外はもう暗くなっています。気をつけて帰ってくださいね。"
    return ""


def _duration(report):
    minutes = int((report.reference_ended_at - report.reference_started_at).total_seconds() // 60)
    hours, rest = divmod(max(minutes, 0), 60)
    if hours and rest:
        return f"{hours}時間{rest}分"
    return f"{hours}時間" if hours else f"{rest}分"


def finish_summary(user, report):
    now = timezone.localtime()
    first = report.work_date.replace(day=1)
    month_days = (
        DailyReport.objects.filter(author=user, work_date__gte=first, work_date__lte=report.work_date)
        .values("work_date").distinct().count()
    )
    thanks = ReportThanks.objects.filter(report__author=user, created_at__date__gte=now.date().replace(day=1)).count()
    upcoming = (
        ShiftPreference.objects.filter(
            user=user, canceled_at__isnull=True, slot__period__active=True, slot__shift_date__gt=now.date(),
        )
        .select_related("slot__period")
        .order_by("slot__shift_date", "slot__period__sort_order")
        .first()
    )
    next_shift = ""
    if upcoming:
        day = upcoming.slot.shift_date
        next_shift = f"{day.month}/{day.day}（{'月火水木金土日'[day.weekday()]}）{upcoming.slot.period.label}"
    return {
        "season_note": _season_note(now),
        "duration": _duration(report),
        "month_days": month_days,
        "month_label": f"{report.work_date.month}月",
        "thanks": thanks,
        "next_shift": next_shift,
    }


def month_footprint(user):
    """SJ のホームに出す「今月のあしあと」。今月の日報の日数・届いた「ありがとう」・次のシフト。"""
    today = timezone.localdate()
    first = today.replace(day=1)
    days = DailyReport.objects.filter(author=user, work_date__gte=first, work_date__lte=today).values("work_date").distinct().count()
    thanks = ReportThanks.objects.filter(report__author=user, created_at__date__gte=first).count()
    upcoming = (
        ShiftPreference.objects.filter(
            user=user, canceled_at__isnull=True, slot__period__active=True, slot__shift_date__gte=today,
        )
        .select_related("slot__period")
        .order_by("slot__shift_date", "slot__period__sort_order")
        .first()
    )
    next_shift = ""
    if upcoming:
        day = upcoming.slot.shift_date
        label = "今日" if day == today else f"{day.month}/{day.day}（{'月火水木金土日'[day.weekday()]}）"
        next_shift = f"{label} {upcoming.slot.period.label}"
    return {"days": days, "thanks": thanks, "next_shift": next_shift, "month": today.month}
