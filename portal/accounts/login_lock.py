"""ログインの試行回数制限（ロック）。

- 同じログインID（またはメールアドレス）で続けて失敗すると、一定時間ログインできなくする。
- ロックされたのが実在するアカウントなら、職員全員に通知する（本人が困っていることに職員が気づけるように）。
- 職員は、本人から連絡があれば「アカウント管理」でロックを解除できる。

記録はキャッシュに置く（データベースには残さない）。ポータルを再起動するとロックも消える。
"""

from datetime import datetime, timedelta
from hashlib import sha256

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone


def _digest(identifier):
    return sha256((identifier or "").strip().lower().encode("utf-8")).hexdigest()


def _failure_key(identifier):
    return f"portal-login-failures:{_digest(identifier)}"


def _locked_key(identifier):
    return f"portal-login-locked:{_digest(identifier)}"


def _limit():
    return settings.PORTAL_LOGIN_MAX_FAILURES


def _seconds():
    return settings.PORTAL_LOGIN_LOCK_SECONDS


def is_locked(identifier):
    return bool(identifier) and cache.get(_failure_key(identifier), 0) >= _limit()


def record_failure(identifier):
    """失敗を1回数える。この失敗でロックが始まったら、その時刻を返す（それ以外は None）。"""
    if not identifier:
        return None
    key = _failure_key(identifier)
    cache.add(key, 0, _seconds())
    try:
        count = cache.incr(key)
    except ValueError:
        count = 1
        cache.set(key, count, _seconds())
    if count < _limit():
        return None
    started = timezone.now()
    # ロックした時点から数えて一定時間にそろえる（画面の「〇分待って」と合わせる）
    cache.set(key, count, _seconds())
    if cache.add(_locked_key(identifier), started.isoformat(), _seconds()):
        return started
    return None


def clear(identifier):
    cache.delete_many([_failure_key(identifier), _locked_key(identifier)])


def account_for(identifier):
    value = (identifier or "").strip()
    if not value:
        return None
    return get_user_model().objects.filter(
        Q(login_id=value.lower()) | Q(email__iexact=value), is_active=True,
    ).first()


def _identifiers(account):
    return [value for value in (account.login_id, account.email) if value]


def locked_until(account):
    """ロック中なら解除される時刻、ロックされていなければ None。"""
    for identifier in _identifiers(account):
        if not is_locked(identifier):
            continue
        started = cache.get(_locked_key(identifier))
        try:
            return datetime.fromisoformat(started) + timedelta(seconds=_seconds())
        except (TypeError, ValueError):
            return timezone.now() + timedelta(seconds=_seconds())
    return None


def unlock(account):
    """ロックを解除する。解除したら True。"""
    was_locked = locked_until(account) is not None
    for identifier in _identifiers(account):
        clear(identifier)
    return was_locked


def notify_staff(account, started):
    """ロックされたことを職員全員に通知し、操作履歴にも残す。"""
    from portal.collaboration.models import AuditEvent, Notification  # 循環 import を避ける

    from .management_access import managed_staff

    recipients = managed_staff().filter(is_active=True).exclude(pk=account.pk).values_list("pk", flat=True)
    dedupe = f"account.locked:{account.pk}:{started.isoformat()}"
    with transaction.atomic():
        AuditEvent.objects.create(actor=None, subject_user=account, action="account.locked")
        for recipient_id in recipients:
            Notification.objects.get_or_create(
                recipient_id=recipient_id, dedupe_key=dedupe,
                defaults={"kind": Notification.Kind.ACCOUNT_LOCKED, "target_id": account.pk},
            )
