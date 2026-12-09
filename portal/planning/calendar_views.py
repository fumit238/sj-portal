from uuid import uuid4

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from portal.accounts.team_access import member_required, team_role
from portal.collaboration.models import AuditEvent

from .calendar_feed import DAY, date_or_today, entries_for, window
from .event_forms import CalendarEventForm
from .models import CalendarEvent


EVENT_FIELDS = ("title", "location", "project", "state", "all_day", "start_at", "end_at")


@member_required
@require_GET
def index(request, *, role):
    anchor = date_or_today(request.GET.get("date"))
    view = "month" if request.GET.get("view") == "month" else "week"
    weeks, previous, following = window(anchor, view)
    today = timezone.localdate()
    entries = entries_for(weeks[0][0], weeks[-1][-1], today)
    days = [
        [
            {
                "date": day, "entries": entries.get(day, ()), "is_today": day == today,
                "weekday": "月火水木金土日"[day.weekday()],
                "outside_month": view == "month" and day.month != anchor.month,
            }
            for day in week
        ]
        for week in weeks
    ]
    return render(request, "planning/calendar_index.html", {
        "view": view, "anchor": anchor, "weeks": days, "previous": previous, "following": following,
        "weekdays": "月火水木金土日",
        "first_day": weeks[0][0], "last_day": weeks[-1][-1], "has_entries": bool(entries),
    })


@member_required
@require_GET
def detail(request, event_id, *, role):
    event = get_object_or_404(CalendarEvent.objects.select_related("owner", "project"), pk=event_id)
    start = timezone.localtime(event.start_at)
    end = timezone.localtime(event.end_at)
    return render(request, "planning/calendar_detail.html", {
        "event": event,
        "can_edit": event.owner_id == request.user.pk,
        "start": start,
        "end": end - DAY if event.all_day else end,
    })


def lock_editor(user):
    actor = get_user_model().objects.select_for_update().get(pk=user.pk)
    if team_role(actor) is None or actor.session_version != user.session_version:
        raise PermissionDenied
    return actor


def record_event(event, actor, action, changed=()):
    AuditEvent.objects.create(
        actor=actor, subject_user=actor, action=action,
        metadata={"event_id": str(event.pk), "state": event.state, "version": event.version, "fields": list(changed)},
    )


@member_required
@require_http_methods(["GET", "POST"])
def create(request, *, role):
    initial = {
        "submission_key": uuid4(),
        "start_date": date_or_today(request.GET.get("date")),
        "all_day": True,
    }
    form = CalendarEventForm(request.POST if request.method == "POST" else None, initial=initial)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            actor = lock_editor(request.user)
            event, created = CalendarEvent.objects.get_or_create(
                pk=form.cleaned_data["submission_key"],
                defaults={"owner": actor, **{field: form.cleaned_data[field] for field in EVENT_FIELDS}},
            )
            if event.owner_id != actor.pk:
                raise PermissionDenied
            if created:
                record_event(event, actor, "calendar_event.created")
        messages.success(request, "イベントを登録しました。")
        return redirect("schedule:detail", event_id=event.pk)
    if form.is_bound and form.has_error("submission_key"):
        data = request.POST.copy()
        data["submission_key"] = str(initial["submission_key"])
        form = CalendarEventForm(data, initial=initial)
        form.add_error(None, "入力内容を確認し、もう一度保存してください。")
    return render(request, "planning/calendar_form.html", {"form": form, "heading": "イベントを登録"})


@member_required
@require_http_methods(["GET", "POST"])
def edit(request, event_id, *, role):
    if request.method == "GET":
        event = get_object_or_404(CalendarEvent, pk=event_id)
        if event.owner_id != request.user.pk:
            raise PermissionDenied
        return render(request, "planning/calendar_form.html", {
            "form": CalendarEventForm(instance=event), "event": event, "heading": "イベントを編集",
        })

    conflict = False
    with transaction.atomic():
        actor = lock_editor(request.user)
        event = get_object_or_404(CalendarEvent.objects.select_for_update(), pk=event_id)
        if event.owner_id != actor.pk:
            raise PermissionDenied
        before = {field: getattr(event, field) for field in EVENT_FIELDS}
        form = CalendarEventForm(request.POST, instance=event)
        if form.is_valid():
            if form.cleaned_data["version"] != event.version:
                form.add_error(None, "別の画面で更新されています。イベントの詳細を開き直して確認してください。")
                conflict = True
            else:
                changed = [field for field in EVENT_FIELDS if form.cleaned_data[field] != before[field]]
                if changed:
                    for field in changed:
                        setattr(event, field, form.cleaned_data[field])
                    event.version += 1
                    event.save(update_fields=[*changed, "version", "updated_at"])
                    record_event(event, actor, "calendar_event.updated", changed)
                messages.success(request, "イベントを保存しました。")
                return redirect("schedule:detail", event_id=event.pk)
    return render(request, "planning/calendar_form.html", {
        "form": form, "event": event, "heading": "イベントを編集",
        "reload_required": form.has_error("version"),
    }, status=409 if conflict else 200)


@member_required
@require_http_methods(["GET", "POST"])
def cancel(request, event_id, *, role):
    if request.method == "GET":
        event = get_object_or_404(CalendarEvent, pk=event_id)
        if event.owner_id != request.user.pk:
            raise PermissionDenied
        if event.state == CalendarEvent.State.CANCELED:
            return redirect("schedule:detail", event_id=event.pk)
        return render(request, "planning/calendar_cancel.html", {"event": event})

    with transaction.atomic():
        actor = lock_editor(request.user)
        event = get_object_or_404(CalendarEvent.objects.select_for_update(), pk=event_id)
        if event.owner_id != actor.pk:
            raise PermissionDenied
        if event.state == CalendarEvent.State.CANCELED:
            return redirect("schedule:detail", event_id=event.pk)
        if request.POST.get("version") != str(event.version):
            return render(request, "planning/calendar_cancel.html", {
                "event": event,
                "conflict": "イベントが更新されています。最新の内容を確認してから中止してください。",
            }, status=409)

        event.state = CalendarEvent.State.CANCELED
        event.version += 1
        event.save(update_fields=["state", "version", "updated_at"])
        record_event(event, actor, "calendar_event.canceled", changed=("state",))
    messages.success(request, "イベントを中止しました。")
    return redirect("schedule:detail", event_id=event.pk)
