from datetime import timedelta

from django.db.models import F, Q
from django.utils import timezone

from portal.accounts.models import RoleGrant
from portal.accounts.team_access import team_role

from .models import WorkRequest


AWAITING = (WorkRequest.Status.PENDING, WorkRequest.Status.DISCUSSING)


def visible_requests(user, role):
    """操作（送信・編集・取り消し・返答）ができる依頼。職員は自分が出した依頼だけ。"""
    if role == RoleGrant.Role.STAFF:
        return WorkRequest.objects.filter(requester=user)
    if role == RoleGrant.Role.SJ:
        return WorkRequest.objects.filter(recipient=user, sent_at__isnull=False)
    return WorkRequest.objects.none()


def readable_requests(user, role):
    """読める依頼。職員は課内の送信済みの依頼をすべて（依頼内容の本文も含めて）読める。
    担当の職員が不在でも状況を引き継げるようにするため。他の職員の下書きは含めない。"""
    if role == RoleGrant.Role.STAFF:
        return WorkRequest.objects.filter(Q(requester=user) | Q(sent_at__isnull=False))
    return visible_requests(user, role)


def awaiting_requests(user, role, now=None):
    """返答待ちで、まだ返答期限を過ぎていない依頼。期限の近い順。"""
    now = now or timezone.now()
    return (
        visible_requests(user, role)
        .filter(status__in=AWAITING)
        .filter(Q(reply_due_at__isnull=True) | Q(reply_due_at__gt=now))
        .order_by(F("reply_due_at").asc(nulls_last=True), "-sent_at")
    )


def home_work_request_context(user):
    """ホームに出す業務依頼の要対応。通知の既読・未読に関係なく、状態で判断する。"""
    role = team_role(user)
    now = timezone.now()
    if role == RoleGrant.Role.SJ:
        pending = awaiting_requests(user, role, now).select_related("requester")
        return {
            "show_reply_requests": True,
            "reply_requests": list(pending[:5]),
            "reply_request_count": pending.count(),
            "reply_soon": now + timedelta(hours=24),
        }
    if role == RoleGrant.Role.STAFF:
        mine = visible_requests(user, role)
        return {
            "show_request_status": True,
            "awaiting_request_count": awaiting_requests(user, role, now).count(),
            "draft_request_count": mine.filter(status=WorkRequest.Status.DRAFT).count(),
        }
    return {}
