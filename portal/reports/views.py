from collections import Counter
from datetime import date
from uuid import uuid4

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from portal.accounts.models import RoleGrant
from portal.accounts.spreadsheet import HEAD, NOTE, TITLE, Sheet, xlsx_response
from portal.collaboration.models import Notification
from portal.tasks.services import TaskProgressConflict

from .access import can_read_reports, report_history_visible_to, report_roles, reports_visible_to
from .forms import CorrectionForm, NewReportForm, ReportSearchForm
from .finish import finish_summary
from .helpers import shift_times, usual_lines
from .models import DailyReport, ReportThanks
from .progress import progress_formset
from .reminders import record_absence
from .services import OverlappingReport, ReportConflict, correct_report, create_report


OVERLAP_MESSAGE = "同じ日の別の日報と時刻が重複しています。出勤・退勤の時刻を確認してください。"


def _requested_work_date(request):
    """ホームの「未提出の日報」から来たとき、その日を出勤日に入れておく。"""
    today = timezone.localdate()
    try:
        requested = date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        return today
    return requested if requested <= today else today


def _draft_key(user, report=None):
    """書きかけを保存する名前（ブラウザーの中だけで使う。利用者ごと・日報ごとに分ける）。"""
    return f"report:{user.pk}:{report.pk if report else 'new'}"


def _require_reader(user):
    if not can_read_reports(user):
        raise PermissionDenied


@login_required
@require_http_methods(["POST"])
def report_absence(request):
    """ホームの「未提出の日報」から、シフトに入っていたが出勤しなかった日を申告する。"""
    if RoleGrant.Role.SJ not in report_roles(request.user):
        raise PermissionDenied
    try:
        day = date.fromisoformat(request.POST.get("date", ""))
    except ValueError:
        day = None
    if day and record_absence(request.user, day):
        messages.success(request, f"{day.month}月{day.day}日を「出勤しなかった日」にしました。日報の未提出には数えません（職員のホームにも表示されます）。")
    else:
        messages.error(request, "この日は「出勤しなかった日」にできません。ホームの「未提出の日報」から操作してください。")
    return redirect("home")


@login_required
@require_http_methods(["GET"])
def report_list(request):
    _require_reader(request.user)
    roles = report_roles(request.user)
    params = request.GET.copy()
    params.pop("page", None)
    search = ReportSearchForm(params or None, show_login_id=RoleGrant.Role.STAFF in roles)
    found = search.apply(reports_visible_to(request.user)).annotate(thanks_count=Count("thanks")).order_by(
        "-work_date", "-reference_started_at", "-pk",
    )
    reports = Paginator(found, 20).get_page(request.GET.get("page"))
    return render(request, "reports/list.html", {
        "reports": reports, "can_write": RoleGrant.Role.SJ in roles, "search": search,
        "filtering": search.is_filtering(),
        # ページを移っても検索条件を保つ
        "querystring": params.urlencode() + "&" if params else "",
        "export_query": params.urlencode(),
    })


@login_required
@require_http_methods(["GET"])
def report_export(request):
    """日報一覧（検索条件があればその結果）を、表の形の Excel ファイルで渡す。"""
    _require_reader(request.user)
    search = ReportSearchForm(request.GET or None)
    if search.is_bound and not search.is_valid():
        return redirect(reverse("reports:list") + "?" + request.GET.urlencode())
    found = search.apply(reports_visible_to(request.user)).order_by(
        "work_date", "reference_started_at", "author__display_name",
    )
    authors = {report.author_id: report.author for report in found}
    name_counts = Counter(author.display_name for author in authors.values())
    staff = RoleGrant.Role.STAFF in report_roles(request.user)
    labels = {}
    for number, (author_id, author) in enumerate(sorted(authors.items()), 1):
        name = author.display_name
        if name_counts[name] > 1:
            identifier = author.login_id if staff and author.login_id else f"区別用 {number}"
            name = f"{name}（{identifier}）"
        labels[author_id] = name
    now = timezone.localtime()
    sheet = Sheet("日報")
    sheet.widths = {0: 12, 1: 5, 2: 13, 3: 8, 4: 8, 5: 46, 6: 40}
    row = sheet.add([("日報", TITLE)], height=30)
    sheet.merge(row, 0, 6)
    condition = _condition_label(search)
    row = sheet.add([(
        f"{now.year}年{now.month}月{now.day}日 {now:%H:%M} 時点　{condition}　出勤・退勤の時刻は参考（勤怠はタイムカード）", NOTE,
    )], height=None)
    sheet.merge(row, 0, 6)
    header = sheet.add([
        ("出勤日", HEAD), ("曜日", HEAD), ("氏名", HEAD), ("出勤", HEAD), ("退勤", HEAD),
        ("本日の業務内容", HEAD), ("引き継ぎ・お願いしたいこと", HEAD),
    ], height=22)
    count = 0
    totals = {}
    for report in found:
        count += 1
        person = totals.setdefault(report.author_id, {"days": set(), "minutes": 0})
        person["days"].add(report.work_date)
        person["minutes"] += max(0, int((report.reference_ended_at - report.reference_started_at).total_seconds() // 60))
        sheet.add([
            report.work_date.strftime("%Y/%m/%d"), "月火水木金土日"[report.work_date.weekday()],
            labels[report.author_id],
            timezone.localtime(report.reference_started_at).strftime("%H:%M"),
            timezone.localtime(report.reference_ended_at).strftime("%H:%M"),
            report.work_summary, report.handover,
        ])
    sheet.freeze_row = header
    sheet.repeat_rows = f"${header}:${header}"
    sheet.filter_range = f"A{header}:G{header + max(count, 1)}"
    summary = Sheet("出勤日数", landscape=False, fit_height=1)
    summary.widths = {0: 16, 1: 12, 2: 16, 3: 13, 4: 13}
    row = summary.add([("SJごとの出勤日数（日報から集計）", TITLE)], height=30)
    summary.merge(row, 0, 4)
    row = summary.add([(f"{condition}　時間は日報の出勤・退勤（参考）から計算。正式な勤怠はタイムカード", NOTE)], height=None)
    summary.merge(row, 0, 4)
    summary.add([("氏名", HEAD), ("日報の日数", HEAD), ("合計時間（参考）", HEAD), ("最初の日", HEAD), ("最後の日", HEAD)], height=22)
    for author_id in sorted(totals, key=labels.__getitem__):
        person = totals[author_id]
        days = person["days"]
        hours, minutes = divmod(person["minutes"], 60)
        summary.add([
            labels[author_id], len(days), f"{hours}時間{minutes:02}分",
            min(days).strftime("%Y/%m/%d"), max(days).strftime("%Y/%m/%d"),
        ])
    if not totals:
        summary.add(["該当する日報はありません", "", "", "", ""])
    today = timezone.localdate()
    return xlsx_response(f"日報_{today.year}{today.month:02}{today.day:02}.xlsx", sheet, summary)


def _condition_label(search):
    if not search.is_filtering():
        return "すべての日報"
    data = search.cleaned_data
    parts = []
    if data.get("q"):
        parts.append(f"言葉「{data['q']}」")
    if data.get("author"):
        parts.append(f"氏名「{data['author'].display_name}」")
    if data.get("date_from") or data.get("date_to"):
        start = data["date_from"].strftime("%Y/%m/%d") if data.get("date_from") else ""
        end = data["date_to"].strftime("%Y/%m/%d") if data.get("date_to") else ""
        parts.append(f"出勤日 {start}〜{end}")
    return "条件：" + "、".join(parts)


@login_required
@require_http_methods(["POST"])
def report_thank(request, report_id):
    """日報に「ありがとう」を送る（もう一度押すと取り消す）。書いた人には通知が届く。"""
    _require_reader(request.user)
    report = get_object_or_404(reports_visible_to(request.user), pk=report_id)
    if report.author_id == request.user.pk:
        raise PermissionDenied
    existing = ReportThanks.objects.filter(report=report, user=request.user)
    if existing.exists():
        existing.delete()
        messages.success(request, "「ありがとう」を取り消しました。")
    else:
        try:
            with transaction.atomic():
                ReportThanks.objects.create(report=report, user=request.user)
                Notification.objects.get_or_create(
                    recipient_id=report.author_id, dedupe_key=f"report.thanked:{report.pk}:{request.user.pk}",
                    defaults={"kind": Notification.Kind.REPORT_THANKED, "target_id": report.pk},
                )
        except IntegrityError:
            pass  # 二重に押された
        messages.success(request, f"{report.author.display_name}さんに「ありがとう」を送りました。")
    return redirect("reports:detail", report_id=report.pk)


@login_required
@require_http_methods(["GET"])
def report_detail(request, report_id):
    _require_reader(request.user)
    report = get_object_or_404(reports_visible_to(request.user), pk=report_id)
    roles = report_roles(request.user)
    can_edit = report.author_id == request.user.pk and RoleGrant.Role.SJ in roles
    thanks = list(report.thanks.select_related("user"))
    if report.author_id == request.user.pk:
        # 自分の日報を開いたら、「ありがとう」の通知は読んだことにする
        Notification.objects.filter(
            recipient=request.user, kind=Notification.Kind.REPORT_THANKED, target_id=report.pk, read_at__isnull=True,
        ).update(read_at=timezone.now())
    saved = request.session.pop(f"report_saved:{report.pk}", None) if can_edit else None
    visible = reports_visible_to(request.user)
    same_day = Q(work_date=report.work_date)
    same_time = same_day & Q(reference_started_at=report.reference_started_at)
    older = visible.filter(
        Q(work_date__lt=report.work_date) | same_day & Q(reference_started_at__lt=report.reference_started_at)
        | same_time & Q(pk__lt=report.pk)
    ).order_by("-work_date", "-reference_started_at", "-pk").first()
    newer = visible.filter(
        Q(work_date__gt=report.work_date) | same_day & Q(reference_started_at__gt=report.reference_started_at)
        | same_time & Q(pk__gt=report.pk)
    ).order_by("work_date", "reference_started_at", "pk").first()
    return render(request, "reports/detail.html", {
        "report": report,
        "older": older,
        "newer": newer,
        "clear_draft": saved["draft"] if saved else "",
        "finish": finish_summary(request.user, report) if saved and saved.get("new") and can_edit else None,
        "can_edit": can_edit,
        "thanks_names": [item.user.display_name for item in thanks],
        "thanked": any(item.user_id == request.user.pk for item in thanks),
        "can_thank": report.author_id != request.user.pk,
        "can_view_history": can_edit or RoleGrant.Role.STAFF in roles,
        "task_updates": report.task_updates.select_related("task"),
    })


@login_required
@require_http_methods(["GET"])
def report_history(request, report_id):
    _require_reader(request.user)
    report = get_object_or_404(report_history_visible_to(request.user), pk=report_id)
    revisions = report.revisions.select_related("edited_by")
    pages = Paginator(revisions, 10).get_page(request.GET.get("page"))
    return render(request, "reports/history.html", {"report": report, "revisions": pages})


@login_required
@require_http_methods(["GET", "POST"])
def report_create(request):
    if RoleGrant.Role.SJ not in report_roles(request.user):
        raise PermissionDenied
    form = NewReportForm(
        request.POST if request.method == "POST" else None,
        initial={"work_date": _requested_work_date(request), "submission_key": uuid4()},
    )
    include_progress = (
        request.method == "POST"
        and request.POST.get("action") != "report_only"
        and "progress-TOTAL_FORMS" in request.POST
    )
    progress, task_labels = progress_formset(request.user, request.POST if include_progress else None)
    status = 200
    progress_error = ""
    if request.method == "POST" and form.is_valid() and (not include_progress or progress.is_valid()):
        updates = progress.selected_updates() if include_progress else {}
        try:
            report = create_report(
                request.user, form.cleaned_data["submission_key"], form.report_values(), progress=updates,
            )
        except OverlappingReport:
            form.add_error(None, OVERLAP_MESSAGE)
        except TaskProgressConflict:
            progress_error = (
                "選択した業務の担当や進捗が変わりました。入力した日報はこのまま保存できます。"
            )
            status = 409
        else:
            draft = f"{_draft_key(request.user)}:{report.work_date.isoformat()}"
            request.session[f"report_saved:{report.pk}"] = {"draft": draft, "new": True}
            return redirect("reports:detail", report_id=report.pk)
    return render(request, "reports/form.html", {
        "form": form, "heading": "日報を書く", "submit_label": "日報を登録",
        "draft_key": _draft_key(request.user),
        "shift_times": shift_times(request.user),
        "usual_lines": usual_lines(request.user),
        "progress": progress,
        "progress_error": progress_error,
        "progress_rows": [(task_labels.get(str(row["task_id"].value())), row) for row in progress],
    }, status=status)


@login_required
@require_http_methods(["GET", "POST"])
def report_correct(request, report_id):
    if RoleGrant.Role.SJ not in report_roles(request.user):
        raise PermissionDenied
    report = get_object_or_404(DailyReport, pk=report_id, author=request.user)
    form = CorrectionForm(
        request.POST if request.method == "POST" else None,
        initial={
            "work_date": report.work_date,
            "start_time": timezone.localtime(report.reference_started_at).time(),
            "end_time": timezone.localtime(report.reference_ended_at).time(),
            "work_summary": report.work_summary,
            "handover": report.handover,
            "revision_no": report.revision_no,
        },
    )
    status = 200
    if request.method == "POST" and form.is_valid():
        try:
            correct_report(request.user, report.pk, form.cleaned_data["revision_no"], form.report_values())
        except OverlappingReport:
            form.add_error(None, OVERLAP_MESSAGE)
        except ReportConflict:
            form.add_error(None, "別の画面で更新されています。最新版を開いて内容を確認してください。")
            status = 409
        else:
            messages.success(request, "日報の訂正を保存しました。")
            request.session[f"report_saved:{report.pk}"] = {"draft": _draft_key(request.user, report), "new": False}
            return redirect("reports:detail", report_id=report.pk)
    return render(request, "reports/form.html", {
        "form": form, "report": report, "heading": "日報を訂正", "submit_label": "訂正を保存",
        "draft_key": _draft_key(request.user, report),
    }, status=status)
