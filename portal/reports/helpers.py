"""日報を書く手間を減らすための補助。"""

import re
from collections import Counter
from datetime import timedelta

from django.utils import timezone

from portal.shifts.models import ShiftPreference

from .models import DailyReport

_BULLET = re.compile(r"^[\s・\-－―*＊●○◦•]+")


def shift_times(user, days=14):
    """最近のシフトの日ごとに、時限の設定から出勤・退勤の時刻を求める（日報の時刻を自動で入れるため）。

    {"2026-11-27": {"start": "13:00", "end": "16:30", "periods": "3限・4限"}, ...}
    """
    today = timezone.localdate()
    rows = (
        ShiftPreference.objects.filter(
            user=user, canceled_at__isnull=True,
            slot__shift_date__range=(today - timedelta(days=days), today),
        )
        .select_related("slot__period")
        .order_by("slot__shift_date", "slot__period__sort_order")
    )
    result = {}
    for row in rows:
        period = row.slot.period
        if period.default_start is None or period.default_end is None:
            continue
        key = row.slot.shift_date.isoformat()
        entry = result.setdefault(key, {"start": period.default_start, "end": period.default_end, "periods": []})
        entry["start"] = min(entry["start"], period.default_start)
        entry["end"] = max(entry["end"], period.default_end)
        entry["periods"].append(period.label)
    return {
        key: {"start": value["start"].strftime("%H:%M"), "end": value["end"].strftime("%H:%M"),
              "periods": "・".join(value["periods"])}
        for key, value in result.items()
    }


def usual_lines(user, limit=8):
    """自分がよく書く業務の行（直近40件の日報から、2回以上書いたもの）。押すと本日の業務内容に入る。"""
    counter = Counter()
    for summary in DailyReport.objects.filter(author=user).order_by("-work_date").values_list("work_summary", flat=True)[:40]:
        for line in summary.splitlines():
            text = _BULLET.sub("", line).strip()
            if 2 <= len(text) <= 40:
                counter[text] += 1
    return [text for text, count in counter.most_common(limit) if count >= 2]
