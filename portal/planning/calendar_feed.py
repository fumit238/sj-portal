from calendar import Calendar
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from itertools import groupby
from urllib.parse import urlencode

from django.urls import reverse
from django.utils import timezone

from portal.shifts.schedule import month_value, neighbor, shared_preferences
from portal.tasks.models import Task

from .models import CalendarEvent, Project


DAY = timedelta(days=1)


@dataclass(frozen=True)
class Entry:
    category: str
    label: str
    title: str
    url: str
    note: str = ""
    state: str = ""


def date_or_today(value):
    try:
        requested = date.fromisoformat(value or "")
    except ValueError:
        return timezone.localdate()
    return requested if 2 <= requested.year <= 9998 else timezone.localdate()


def window(anchor, view):
    if view == "month":
        weeks = Calendar().monthdatescalendar(anchor.year, anchor.month)
        start = anchor.replace(day=1)
        return weeks, neighbor(start, -1), neighbor(start, 1)
    start = anchor - timedelta(days=anchor.weekday())
    return [[start + i * DAY for i in range(7)]], start - 7 * DAY, start + 7 * DAY


def midnight(day):
    return timezone.make_aware(datetime.combine(day, time.min))


def event_days(events, first, last):
    for event in events:
        start_at = timezone.localtime(event.start_at)
        end_at = timezone.localtime(event.end_at)
        first_day = max(first, start_at.date())
        last_day = min(last, (end_at - timedelta(microseconds=1)).date())
        url = reverse("schedule:detail", args=[event.pk])
        for offset in range((last_day - first_day).days + 1):
            day = first_day + offset * DAY
            if event.all_day:
                timing = "終日"
            else:
                start = start_at.strftime("%H:%M") if day == start_at.date() else "00:00"
                end = end_at.strftime("%H:%M") if day == end_at.date() else "24:00"
                timing = f"{start}〜{end}"
            note = f"{timing}・{event.location}" if event.location else timing
            yield day, Entry("event", event.get_state_display(), event.title, url, note, event.state)


def entries_for(first, last, today):
    entries = defaultdict(list)
    events = CalendarEvent.objects.filter(start_at__lt=midnight(last + DAY), end_at__gt=midnight(first))
    for day, item in event_days(events, first, last):
        entries[day].append(item)

    projects = Project.objects.filter(target_on__range=(first, last)).exclude(stage=Project.Stage.CANCELED).order_by("name", "pk")
    for project in projects:
        entries[project.target_on].append(Entry(
            "project", "企画予定", project.name, reverse("planning:detail", args=[project.pk]), project.get_stage_display(),
        ))

    tasks = Task.objects.filter(due_date__range=(first, last)).exclude(status=Task.Status.CANCELED).order_by("title", "pk")
    for task in tasks:
        entries[task.due_date].append(Entry(
            "task", "業務締切", task.title, reverse("tasks:detail", args=[task.pk]), task.get_status_display(),
        ))

    preferences = shared_preferences(first, last, today).order_by(
        "slot__shift_date", "slot__period__sort_order", "slot_id", "user__display_name", "user_id",
    )
    for _slot_id, rows in groupby(preferences, key=lambda row: row.slot_id):
        preferences_in_slot = list(rows)
        slot = preferences_in_slot[0].slot
        day = slot.shift_date
        names = "、".join(row.user.display_name for row in preferences_in_slot)
        url = f"{reverse('shifts:month')}?{urlencode({'month': month_value(day)})}"
        entries[day].append(Entry("shift", "勤務希望", slot.period.label, url, names))
    return entries
