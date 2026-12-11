from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from portal.accounts.models import RoleGrant
from portal.accounts.team_access import team_role
from portal.collaboration.inbox import notifications_with_titles, visible_notifications
from portal.collaboration.models import Notification

from .access import (
    announcement_member_required, published_receipts, staff_required, staff_visible_announcements,
)
from .forms import AnnouncementForm, VersionForm
from .models import Announcement
from .services import RecipientUnavailable, publish_locked, record_event, record_view


@announcement_member_required
@require_GET
@never_cache
def index(request, *, role):
    if role == RoleGrant.Role.STAFF:
        announcements = (
            staff_visible_announcements(request.user)
            .select_related("author", "target_recipient")
            .annotate(
                total_count=Count("recipients"),
                read_count=Count("recipients", filter=Q(recipients__read_at__isnull=False)),
            )
        )
        words = _search_words(request)
        if words:
            announcements = announcements.filter(_matches(words))
        return render(request, "announcements/staff_list.html", {
            "announcements": announcements, "query": request.GET.get("q", "").strip(), "searching": bool(words),
        })

    # SJ には全員向けと自分あての両方を出す（自分あてには「あなた宛て」と表示）
    receipts = published_receipts(request.user).select_related(
        "announcement", "announcement__author",
    )
    words = _search_words(request)
    if words:
        receipts = receipts.filter(_matches(words, "announcement__"))
    return render(request, "announcements/member_list.html", {
        "receipts": receipts.order_by("-delivered_at", "-announcement_id"),
        "query": request.GET.get("q", "").strip(), "searching": bool(words),
    })


@announcement_member_required
@require_GET
@never_cache
def detail(request, announcement_id, *, role):
    if role == RoleGrant.Role.STAFF:
        visible = staff_visible_announcements(request.user).select_related("author", "target_recipient")
        return _render_detail(request, get_object_or_404(visible, pk=announcement_id), is_staff=True)

    receipt = get_object_or_404(
        published_receipts(request.user).select_related("announcement", "announcement__author"),
        announcement_id=announcement_id,
    )
    response = _render_detail(request, receipt.announcement, is_staff=False)
    if receipt.read_at is None:
        record_view(request.user, announcement_id)
    return response


def _render_detail(request, announcement, *, is_staff, conflict=""):
    is_owner = is_staff and announcement.author_id == request.user.pk
    counts = None
    if is_owner and announcement.published_at is not None:
        counts = announcement.recipients.aggregate(total=Count("user"), read=Count("read_at"))
    return render(request, "announcements/detail.html", {
        "announcement": announcement,
        "is_staff": is_staff,
        "is_owner": is_owner,
        "counts": counts,
        "unread_count": (counts["total"] - counts["read"]) if counts else 0,
        "conflict": conflict,
    }, status=409 if conflict else 200)


@staff_required
@require_http_methods(["GET", "POST"])
def create(request, *, individual=False):
    if individual:
        # 特定のSJへの連絡は「個別メッセージ」に一本化した（過去に作成したものは表示・配信できる）
        messages.info(request, "特定のSJへの連絡は、個別メッセージで送ってください。")
        return redirect("messaging:start")
    form = AnnouncementForm(
        request.POST if request.method == "POST" else None, individual=individual,
        initial={"submission_key": uuid4()},
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            announcement, created = Announcement.objects.get_or_create(
                pk=form.cleaned_data["submission_key"],
                defaults={
                    "author": request.user, "title": form.cleaned_data["title"], "body": form.cleaned_data["body"],
                    "target_recipient": form.cleaned_data.get("target_recipient"),
                },
            )
            if announcement.author_id != request.user.pk or (announcement.target_recipient_id is not None) != individual:
                raise PermissionDenied
            if created:
                record_event(announcement, "announcement.created")
        messages.success(request, "下書きを保存しました。まだ配信されていません。内容を確認して配信してください。")
        return redirect("announcements:detail", announcement_id=announcement.pk)
    heading = "特定のSJへのお知らせを作成" if individual else "全員へのお知らせを作成"
    return render(request, "announcements/form.html", {"form": form, "heading": heading, "individual": individual})


@staff_required
@require_http_methods(["GET", "POST"])
def edit(request, announcement_id):
    owned = Announcement.objects.filter(author=request.user)
    if request.method == "GET":
        announcement = get_object_or_404(owned, pk=announcement_id, state=Announcement.State.DRAFT)
        return render(request, "announcements/form.html", {
            "form": AnnouncementForm(instance=announcement), "announcement": announcement, "heading": "下書きを修正",
            "individual": announcement.target_recipient_id is not None,
        })

    status = 200
    with transaction.atomic():
        announcement = get_object_or_404(owned.select_for_update(), pk=announcement_id)
        if announcement.state != Announcement.State.DRAFT:
            return _render_detail(request, announcement, is_staff=True, conflict="このお知らせは公開または取り下げ済みです。")
        form = AnnouncementForm(request.POST, instance=announcement)
        if form.is_valid():
            if form.cleaned_data["version"] == announcement.version:
                changed = [field for field in form.Meta.fields if field in form.changed_data]
                if changed:
                    announcement.version += 1
                    announcement.save(update_fields=[*changed, "version", "updated_at"])
                    record_event(announcement, "announcement.updated", fields=changed)
                messages.success(request, "下書きを保存しました。")
                return redirect("announcements:detail", announcement_id=announcement.pk)

            form.add_error(None, "下書きが更新されています。最新版を開いて内容を確認してください。")
            status = 409
    return render(request, "announcements/form.html", {
        "form": form, "announcement": announcement, "heading": "下書きを修正",
        "individual": announcement.target_recipient_id is not None,
    }, status=status)


@staff_required
@require_POST
@transaction.atomic
def publish(request, announcement_id):
    announcement = get_object_or_404(Announcement.objects.select_for_update(), pk=announcement_id, author=request.user)
    if announcement.state == Announcement.State.PUBLISHED:
        return redirect("announcements:detail", announcement_id=announcement.pk)
    if announcement.state != Announcement.State.DRAFT:
        return _render_detail(request, announcement, is_staff=True, conflict="取り下げ済みのお知らせです。新しい下書きから配信してください。")

    form = VersionForm(request.POST)
    if not form.is_valid():
        return _render_detail(request, announcement, is_staff=True, conflict="操作を受け付けられませんでした。この画面を開き直してから配信してください。")
    if form.cleaned_data["version"] != announcement.version:
        return _render_detail(request, announcement, is_staff=True, conflict="下書きが更新されています。本文を確認してから配信してください。")
    try:
        publish_locked(announcement)
    except RecipientUnavailable:
        return _render_detail(request, announcement, is_staff=True, conflict="この宛先には送信できません。下書きで有効なSJアカウントを選び直してください。")
    message = "選んだSJアカウントに送信しました。" if announcement.target_recipient_id else "お知らせを配信しました。"
    messages.success(request, message)
    return redirect("announcements:detail", announcement_id=announcement.pk)


@staff_required
@require_POST
@transaction.atomic
def withdraw(request, announcement_id):
    announcement = get_object_or_404(Announcement.objects.select_for_update(), pk=announcement_id, author=request.user)
    if announcement.state == Announcement.State.DRAFT:
        return _render_detail(request, announcement, is_staff=True, conflict="このお知らせはまだ配信されていません。")
    if announcement.state == Announcement.State.PUBLISHED:
        announcement.state = Announcement.State.WITHDRAWN
        announcement.withdrawn_at = timezone.now()
        announcement.version += 1
        announcement.save(update_fields=["state", "withdrawn_at", "version", "updated_at"])
        record_event(announcement, "announcement.withdrawn")
        messages.success(request, "お知らせを取り下げました。")
    return redirect("announcements:detail", announcement_id=announcement.pk)


@announcement_member_required
@require_GET
@never_cache
def notifications(request, *, role):
    return render(request, "announcements/notifications.html", {
        "notifications": notifications_with_titles(request.user, role),
        "lock_minutes": max(1, settings.PORTAL_LOGIN_LOCK_SECONDS // 60),
    })


@announcement_member_required
@require_POST
def mark_notification_read(request, notification_id, *, role):
    visible = visible_notifications(request.user, role)
    notification = get_object_or_404(visible, pk=notification_id)
    visible.filter(pk=notification.pk, read_at__isnull=True).update(read_at=timezone.now())
    return redirect("announcements:notifications")


@announcement_member_required
@require_POST
def mark_all_notifications_read(request, *, role):
    """通知をまとめて既読にする（お知らせやメッセージ本体の既読には影響しない）。"""
    updated = visible_notifications(request.user, role).filter(read_at__isnull=True).update(read_at=timezone.now())
    if updated:
        messages.success(request, f"{updated} 件の通知を既読にしました。")
    return redirect("announcements:notifications")


@require_GET
@never_cache
def notification_count(request):
    """右上の通知の数。画面を開いたままでも1分ごとに新しくするために使う。

    画面が自動で呼ぶので、ログインの期限は延ばさない（延ばすと自動ログアウトされなくなる）。
    """
    request.portal_passive = True
    if not request.user.is_authenticated:
        return JsonResponse({"unread": 0, "signed_in": False, "version": settings.APP_VERSION})
    role = team_role(request.user)
    if role == RoleGrant.Role.SJ:
        from portal.shifts.home import ensure_shift_deadline_notice
        ensure_shift_deadline_notice(request.user)
    unread = 0 if role is None else visible_notifications(request.user, role).filter(read_at__isnull=True).count()
    latest = None
    if role == RoleGrant.Role.SJ:
        receipt = (
            published_receipts(request.user).filter(read_at__isnull=True)
            .select_related("announcement").order_by("-delivered_at", "-announcement_id").first()
        )
        if receipt:
            latest = {
                "id": str(receipt.announcement_id), "title": receipt.announcement.title,
                "delivered_at": receipt.delivered_at.isoformat(timespec="microseconds"),
                "url": reverse("announcements:detail", args=[receipt.announcement_id]),
            }
    return JsonResponse({"unread": unread, "signed_in": True, "latest_announcement": latest, "version": settings.APP_VERSION})


@login_required
@require_POST
def keep_alive(request):
    """「ログインを続ける」ボタン。ふつうの操作と同じく、ログインの期限を延ばす。"""
    return JsonResponse({"ok": True})


def _search_words(request):
    return (request.GET.get("q") or "").split()[:10]


def _matches(words, prefix=""):
    condition = Q()
    for word in words:
        condition &= Q(**{f"{prefix}title__icontains": word}) | Q(**{f"{prefix}body__icontains": word})
    return condition


@staff_required
@require_POST
def remind_unread(request, announcement_id):
    """配信したお知らせを、まだ読んでいない人にだけもう一度通知する（1日1回まで）。"""
    announcement = get_object_or_404(
        Announcement.objects.filter(author=request.user, state=Announcement.State.PUBLISHED), pk=announcement_id,
    )
    today = timezone.localdate()
    unread = list(announcement.recipients.filter(read_at__isnull=True, user__is_active=True).values_list("user_id", flat=True))
    kind = Notification.Kind.ANNOUNCEMENT_PUBLISHED
    created = 0
    for user_id in unread:
        _, made = Notification.objects.get_or_create(
            recipient_id=user_id, dedupe_key=f"{kind}:{announcement.pk}:remind:{today.isoformat()}",
            defaults={"kind": kind, "target_id": announcement.pk},
        )
        created += int(made)
    if created:
        messages.success(request, f"まだ読んでいない {created} 人に、もう一度通知しました。")
    elif unread:
        messages.info(request, "今日はすでにもう一度通知しています（1日1回までです）。")
    else:
        messages.info(request, "全員が読んでいます。")
    return redirect("announcements:detail", announcement_id=announcement.pk)
