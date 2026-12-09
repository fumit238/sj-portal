from calendar import monthrange
from datetime import date, time
from collections import defaultdict

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from portal.accounts.models import RoleGrant
from portal.accounts.spreadsheet import CENTER, EMPTY, HEAD, NOTE, ROW_HEAD, TITLE, Sheet, xlsx_response
from portal.accounts.team_access import team_role

from .forms import MonthPreferencesForm
from .home import deadline_for, deadline_state
from .models import ShiftPeriod
from .schedule import (
    MonthSelection, can_edit_preferences, month_label, month_value, neighbor, parse_month,
    preference_key, saved_selection, selectable_slots, shared_preferences, weeks_for_month,
)
from .services import StaleShiftSelection, save_month


def _calendar(month, periods, picks, names):
    weeks = []
    for dates in weeks_for_month(month):
        rows = []
        for period in periods:
            cells = []
            for day, weekday in dates:
                key = preference_key(day, period.code) if day is not None else ""
                cells.append({
                    "day": day, "weekday": weekday, "key": key, "checked": key in picks, "names": names.get(key, []),
                    "period": period,
                })
            rows.append({"period": period, "cells": cells})
        # スマートフォン用：1行＝1日（横に勤務枠を並べる）。横にスクロールしなくても見られる
        days = [
            {"day": day, "weekday": weekday, "cells": [row["cells"][index] for row in rows]}
            for index, (day, weekday) in enumerate(dates) if day is not None
        ]
        weeks.append({"dates": dates, "rows": rows, "days": days})
    return weeks


def _month_context(month, periods, picks=None, names=None):
    previous = neighbor(month, -1)
    following = neighbor(month, 1)
    return {
        "month": month_value(month),
        "month_label": month_label(month),
        "previous": month_value(previous) if previous else None,
        "following": month_value(following) if following else None,
        "weeks": _calendar(month, periods, picks or set(), names or {}),
        # 今日の列を目立たせる（どこを見ればよいかがすぐ分かるように）
        "today": timezone.localdate(),
    }


def _shared_month(request):
    # 勤務希望には氏名が並ぶため、SJ と職員にだけ見せる
    if team_role(request.user) is None:
        raise PermissionDenied
    month = parse_month(request.GET.get("month"))
    periods = list(ShiftPeriod.objects.filter(active=True))
    last = month.replace(day=monthrange(month.year, month.month)[1])
    preferences = shared_preferences(month, last, timezone.localdate()).order_by("user__display_name", "user__email")
    names = defaultdict(list)
    for item in preferences:
        names[preference_key(item.slot.shift_date, item.slot.period.code)].append(item.user.display_name)
    return month, last, periods, names


def _notify_changed_by_staff(owner, month):
    from portal.collaboration.models import Notification  # 循環 import を避ける

    Notification.objects.create(
        recipient=owner, kind=Notification.Kind.SHIFT_CHANGED, target_id=owner.pk,
        dedupe_key=f"shift.changed:{month_value(month)}:{timezone.now().isoformat()}",
    )


@login_required
@require_http_methods(["GET"])
def month_view(request):
    month, _, periods, names = _shared_month(request)
    context = _month_context(month, periods, names=names)
    context["can_edit"] = can_edit_preferences(request.user)
    if team_role(request.user) == RoleGrant.Role.STAFF:
        context["members"] = _sj_members()
    context["printed_at"] = timezone.localtime()
    return render(request, "shifts/month.html", context)


@login_required
@require_http_methods(["GET"])
def month_export(request):
    """月間シフトを、画面と同じ「週ごとの表」の形の Excel ファイルで渡す。"""
    month, _, periods, names = _shared_month(request)
    label = month_label(month)
    now = timezone.localtime()
    sheet = Sheet(f"{label}の月間シフト", fit_height=1)
    sheet.widths = {0: 9, **{column: 21 for column in range(1, 6)}}
    row = sheet.add([(f"{label}の月間シフト", TITLE)], height=30)
    sheet.merge(row, 0, 5)
    row = sheet.add([(
        f"{now.year}年{now.month}月{now.day}日 {now:%H:%M} 時点　入力された勤務希望が、そのまま勤務日です。", NOTE,
    )], height=None)
    sheet.merge(row, 0, 5)
    for week in weeks_for_month(month):
        sheet.blank(height=8)
        sheet.add([("勤務枠", ROW_HEAD)] + [
            (f"{day.month}/{day.day}（{weekday}）" if day else weekday, HEAD) for day, weekday in week
        ], height=22)
        for period in periods:
            cells = [(period.label, ROW_HEAD)]
            for day, _ in week:
                if day is None:
                    cells.append(("", EMPTY))
                else:
                    cells.append(("\n".join(names.get(preference_key(day, period.code), [])), CENTER))
            sheet.add(cells)
            if sheet.rows[-1][1] is None:
                sheet.rows[-1] = (sheet.rows[-1][0], 24)
    return xlsx_response(f"月間シフト_{month.year}年{month.month}月.xlsx", sheet)


def _copy_previous_month(request, owner, month, available):
    """先月に入れた「曜日と勤務枠」と同じ枠に、今月もチェックを入れる（保存はしない）。"""
    previous = neighbor(month, -1)
    pattern = set()
    if previous is not None:
        for key in saved_selection(owner, previous).picks:
            day, code = key.split(":")
            pattern.add((date.fromisoformat(day).weekday(), code))
    picks = {
        key for key, (day, period) in available.items() if (day.weekday(), str(period.code)) in pattern
    }
    if picks:
        messages.info(request, f"{month_label(previous)}と同じ曜日・勤務枠にチェックを入れました（{len(picks)} 枠）。"
                               "祝日や予定のある日を外してから「勤務希望を保存」を押してください。まだ保存されていません。")
    else:
        messages.info(request, f"{month_label(previous) if previous else '先月'}の勤務希望がないため、写せませんでした。")
    return picks, bool(picks)


def _preference_owner(request):
    """勤務希望を入力する相手。SJ は自分。職員は ?member= で選んだ SJ（代わりに入力する）。"""
    member_id = request.GET.get("member")
    if member_id and team_role(request.user) == RoleGrant.Role.STAFF:
        try:
            member = get_user_model().objects.get(pk=member_id, is_active=True)
        except (get_user_model().DoesNotExist, ValueError, ValidationError):
            raise Http404
        if not can_edit_preferences(member):
            raise Http404
        return member
    if not can_edit_preferences(request.user):
        raise PermissionDenied
    return request.user


def _sj_members():
    return get_user_model().objects.filter(
        is_active=True, role_grants__role=RoleGrant.Role.SJ,
    ).order_by("display_name")


@login_required
@require_http_methods(["GET", "POST"])
def my_preferences(request):
    owner = _preference_owner(request)
    by_staff = owner.pk != request.user.pk

    month = parse_month(request.GET.get("month"))
    periods = list(ShiftPeriod.objects.filter(active=True))
    available = selectable_slots(month, periods)
    current = saved_selection(owner, month)
    status = 200
    form = MonthPreferencesForm(
        request.POST if request.method == "POST" else None,
        available=available,
        initial={"version": current.token, "no_preference": current.no_preference},
    )
    picks = current.picks
    prefilled = False
    if request.method == "GET" and request.GET.get("copy") == "previous" and current.status == "未入力":
        picks, prefilled = _copy_previous_month(request, owner, month, available)
    if request.method == "POST":
        picks = set(request.POST.getlist("slots"))
        if form.is_valid():
            unavailable = current.picks - available.keys()
            no_preference = form.cleaned_data["no_preference"]
            if unavailable and no_preference:
                form.add_error("no_preference", "表示されていない枠に勤務希望が残っています。")
            else:
                selected = MonthSelection(
                    frozenset(form.cleaned_data["slots"]) | unavailable, no_preference,
                )
                try:
                    save_month(owner, month, selected, form.cleaned_data["version"], available)
                except StaleShiftSelection:
                    form.add_error(None, "別の画面で更新されています。ページを開き直して確認してください。")
                    status = 409
                else:
                    if by_staff:
                        _notify_changed_by_staff(owner, month)
                        messages.success(request, f"{owner.display_name}さんの{month_label(month)}の勤務希望を保存しました。本人に通知が届きます。")
                        return redirect(reverse("shifts:mine") + f"?month={month_value(month)}&member={owner.pk}")
                    messages.success(request, f"{month_label(month)}の勤務希望を保存しました。")
                    return redirect(reverse("shifts:mine") + "?month=" + month_value(month))

    context = _month_context(month, periods, picks=picks)
    previous = neighbor(month, -1)
    context.update(
        form=form, own_status=current.status, prefilled=prefilled,
        owner=owner, by_staff=by_staff, members=_sj_members() if team_role(request.user) == RoleGrant.Role.STAFF else [],
        can_copy_previous=current.status == "未入力" and previous is not None and bool(saved_selection(owner, previous).picks),
        previous_label=month_label(previous) if previous else "",
        deadline=deadline_for(month), deadline_state=deadline_state(month, current.status),
    )
    return render(request, "shifts/my_preferences.html", context, status=status)


@login_required
@require_http_methods(["GET", "POST"])
def period_times(request):
    """職員が、1限〜4限などの開始・終了時刻を設定する。SJ が日報を書くとき、シフトから時刻を自動で入れるのに使う。"""
    if team_role(request.user) != RoleGrant.Role.STAFF:
        raise PermissionDenied
    periods = list(ShiftPeriod.objects.filter(active=True))
    errors = {}
    if request.method == "POST":
        values = {}
        for period in periods:
            start = (request.POST.get(f"start-{period.pk}") or "").strip()
            end = (request.POST.get(f"end-{period.pk}") or "").strip()
            try:
                start_time = time.fromisoformat(start) if start else None
                end_time = time.fromisoformat(end) if end else None
            except ValueError:
                errors[period.pk] = "時刻の形が正しくありません。"
                continue
            if (start_time is None) != (end_time is None):
                errors[period.pk] = "開始と終了の両方を入れてください（使わない時限は両方とも空にします）。"
            elif start_time and end_time <= start_time:
                errors[period.pk] = "終了は開始より後にしてください。"
            else:
                values[period.pk] = (start_time, end_time)
        if not errors:
            for period in periods:
                period.default_start, period.default_end = values[period.pk]
                period.save(update_fields=["default_start", "default_end"])
            messages.success(request, "時限の時刻を保存しました。SJ が日報を書くとき、シフトから時刻が自動で入ります。")
            return redirect("shifts:periods")
        for period in periods:
            period.form_start = request.POST.get(f"start-{period.pk}", "")
            period.form_end = request.POST.get(f"end-{period.pk}", "")
    else:
        for period in periods:
            period.form_start = period.default_start.strftime("%H:%M") if period.default_start else ""
            period.form_end = period.default_end.strftime("%H:%M") if period.default_end else ""
    for period in periods:
        period.error = errors.get(period.pk, "")
    return render(request, "shifts/periods.html", {"periods": periods, "has_errors": bool(errors)}, status=400 if errors else 200)

