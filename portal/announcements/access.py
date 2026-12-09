from datetime import timedelta

from django.db.models import Count, Q
from django.utils import timezone

from portal.accounts.team_access import active_recipients, member_required as announcement_member_required
from portal.accounts.team_access import staff_required, team_role as announcement_role
from portal.accounts.models import RoleGrant
from portal.collaboration.models import Notification

from .models import Announcement, AnnouncementRecipient


def staff_visible_announcements(user):
    return Announcement.objects.filter(
        Q(author=user) | Q(state=Announcement.State.PUBLISHED, target_recipient__isnull=True)
    )


def published_receipts(user):
    """SJ が受け取ったお知らせ。全員向けと、自分あて（個別）の両方。"""
    return AnnouncementRecipient.objects.filter(
        Q(announcement__target_recipient__isnull=True) | Q(announcement__target_recipient=user),
        user=user,
        announcement__state=Announcement.State.PUBLISHED,
    )


def broadcast_receipts(user):
    return published_receipts(user).filter(announcement__target_recipient__isnull=True)


def announcement_notifications(user):
    targets = published_receipts(user).order_by()
    return Notification.objects.filter(
        recipient=user, kind=Notification.Kind.ANNOUNCEMENT_PUBLISHED,
        target_id__in=targets.values("announcement_id"),
    )


UNREAD_LOOKBACK_DAYS = 30


def staff_unread_announcements(user, limit=5):
    """職員が配信したお知らせのうち、まだ読んでいないSJがいるもの（直近30日・新しい順）。"""
    since = timezone.now() - timedelta(days=UNREAD_LOOKBACK_DAYS)
    announcements = list(
        Announcement.objects.filter(author=user, state=Announcement.State.PUBLISHED, published_at__gte=since)
        .annotate(
            total_count=Count("recipients"),
            unread_count=Count("recipients", filter=Q(recipients__read_at__isnull=True)),
        )
        .filter(unread_count__gt=0)
        .order_by("-published_at")
    )
    rows = []
    for announcement in announcements[:limit]:
        names = list(
            announcement.recipients.filter(read_at__isnull=True)
            .order_by("user__display_name").values_list("user__display_name", flat=True)
        )
        rows.append({"announcement": announcement, "unread_names": names})
    return rows, len(announcements)


def home_announcement_context(user):
    if announcement_role(user) == RoleGrant.Role.STAFF:
        rows, total = staff_unread_announcements(user)
        return {"show_unread_announcements": True, "unread_announcement_rows": rows, "unread_announcement_total": total}
    if announcement_role(user) != RoleGrant.Role.SJ:
        return {}
    # 自分あてのお知らせも「お知らせ」の未読に含める（以前は通知にしか出なかった）
    unread = published_receipts(user).filter(read_at__isnull=True)
    return {
        "unread_announcements": unread.count(),
        # ホームのいちばん上に出す（届いたことにすぐ気づけるように）
        "new_announcements": list(
            unread.select_related("announcement", "announcement__author").order_by("-delivered_at", "-announcement_id")[:3]
        ),
    }
