from django.db.models import Case, CharField, Exists, OuterRef, Q, Subquery, UUIDField, When

from django.contrib.auth import get_user_model

from portal.accounts.models import RoleGrant
from portal.accounts.team_access import team_role
from portal.announcements.access import announcement_notifications
from portal.announcements.models import Announcement
from portal.messaging.access import visible_messages
from portal.messaging.models import Message
from portal.reports.models import DailyReport
from portal.tasks.models import Task
from portal.work_requests.access import visible_requests
from portal.work_requests.models import WorkRequest

from .models import Notification


def visible_notifications(user, role):
    notices = announcement_notifications(user).order_by() if role == RoleGrant.Role.SJ else Notification.objects.none()
    requests = visible_requests(user, role).order_by()
    tasks = Task.objects.filter(
        Q(assignments__user=user) | Q(originating_request__requester=user),
        originating_request__isnull=False,
    ).order_by()
    # ログインのロックの知らせは職員だけが見る（アカウント管理で解除できるのは職員だけ）
    locks = Q(kind=Notification.Kind.ACCOUNT_LOCKED) if role == RoleGrant.Role.STAFF else Q(pk__in=[])
    # 勤務希望の知らせは SJ 本人だけが見る
    shifts = Q(kind__startswith="shift.") if role == RoleGrant.Role.SJ else Q(pk__in=[])
    return Notification.objects.filter(recipient=user).filter(
        locks
        | Q(pk__in=notices.values("pk"))
        | Q(kind__startswith="work_request.", target_id__in=requests.values("pk"))
        | Q(kind__startswith="task.", target_id__in=tasks.values("pk"))
        | Q(kind=Notification.Kind.MESSAGE_RECEIVED, target_id__in=visible_messages(user).order_by().values("pk"))
        | Q(kind=Notification.Kind.REPORT_THANKED, target_id__in=DailyReport.objects.filter(author=user).order_by().values("pk"))
        | shifts
    )


def notifications_with_titles(user, role):
    announcements = Announcement.objects.filter(pk=OuterRef("target_id"))
    requests = WorkRequest.objects.filter(pk=OuterRef("target_id"))
    tasks = Task.objects.filter(pk=OuterRef("target_id"))
    messages = Message.objects.filter(pk=OuterRef("target_id"))
    accounts = get_user_model().objects.filter(pk=OuterRef("target_id"))
    return visible_notifications(user, role).annotate(
        target_title=Case(
            When(kind__startswith="work_request.", then=Subquery(requests.values("share_title")[:1])),
            When(kind__startswith="task.", then=Subquery(tasks.values("title")[:1])),
            When(kind=Notification.Kind.MESSAGE_RECEIVED, then=Subquery(messages.values("sender__display_name")[:1])),
            When(kind=Notification.Kind.ACCOUNT_LOCKED, then=Subquery(accounts.values("display_name")[:1])),
            default=Subquery(announcements.values("title")[:1]), output_field=CharField(),
        ),
        is_individual=Exists(announcements.filter(target_recipient__isnull=False)),
        message_conversation_id=Subquery(messages.values("conversation_id")[:1], output_field=UUIDField()),
        report_work_date=Subquery(DailyReport.objects.filter(pk=OuterRef("target_id")).values("work_date")[:1]),
    )


def home_notification_context(user):
    role = team_role(user)
    if role is None:
        return {}
    return {
        "show_announcement_notifications": True,
        "unread_notifications": visible_notifications(user, role).filter(read_at__isnull=True).count(),
    }
