"""アカウント管理（職員だけが使える）。

職員アカウントとSJアカウントを、画面から追加・変更・初期パスワード再発行・停止・再開できる。
「削除」は行わず「停止」とする（日報や依頼などの記録とのつながりを残すため）。
"""
from functools import wraps

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.hashers import check_password
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from portal.collaboration.models import AuditEvent

from . import login_lock
from .management_access import can_manage_accounts, managed_members, managed_staff
from .management_forms import AccountEditForm, MemberCreationForm, StaffCreationForm, TemporaryPasswordForm
from .models import RoleGrant


ACCOUNT_EVENTS = {
    "account.member_created": "SJアカウント作成",
    "account.staff_created": "職員アカウント作成",
    "account.admin_bootstrapped": "職員アカウント作成",
    "account.password_reissued": "初期パスワード再発行",
    "account.member_suspended": "アカウント停止",
    "account.member_reactivated": "アカウント再開",
    "account.updated": "アカウント情報の変更",
    "account.locked": "ログインのロック（続けて失敗）",
    "account.unlocked": "ログインのロックを解除",
}

KINDS = {
    "member": {"label": "SJ", "queryset": managed_members},
    "staff": {"label": "職員", "queryset": managed_staff},
}


def staff_required(view):
    @login_required
    @wraps(view)
    def guarded(request, *args, **kwargs):
        if not can_manage_accounts(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return guarded


def _accounts(kind):
    if kind not in KINDS:
        raise Http404
    return KINDS[kind]["queryset"]()


def _log(actor, subject, action):
    AuditEvent.objects.create(actor=actor, subject_user=subject, action=action)


def _with_lock_state(accounts):
    """各アカウントに、ログインのロックが解除される時刻（ロック中でなければ None）を付ける。"""
    accounts = list(accounts)
    for account in accounts:
        account.locked_until = login_lock.locked_until(account) if account.is_active else None
    return accounts


@staff_required
@require_http_methods(["GET"])
def member_list(request):
    events = AuditEvent.objects.filter(action__in=ACCOUNT_EVENTS).select_related(
        "actor", "subject_user"
    )[:20]
    return render(request, "accounts/member_list.html", {
        "staff_accounts": _with_lock_state(managed_staff()),
        "members": _with_lock_state(managed_members()),
        "recent_events": [(event, ACCOUNT_EVENTS[event.action]) for event in events],
    })


# ---------- 追加 ----------

def _create(request, *, kind, form_class, identifier, role, action, heading):
    form = form_class(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            with transaction.atomic():
                account = get_user_model().objects.create_user(
                    **{identifier: data[identifier]}, display_name=data["display_name"],
                    password=data["password1"], must_change_password=True,
                )
                RoleGrant.objects.create(user=account, role=role, granted_by=request.user)
                _log(request.user, account, action)
        except IntegrityError:
            if not get_user_model().objects.filter(**{identifier: data[identifier]}).exists():
                raise
            form.add_error(identifier, "このログインIDは登録済みです。" if identifier == "login_id" else "このメールアドレスは登録済みです。")
        else:
            messages.success(request, f"{KINDS[kind]['label']}アカウント「{account.display_name}」を作成しました。初期パスワードを本人に伝えてください。")
            return redirect("accounts:member_list")
    return render(request, "accounts/member_form.html", {
        "form": form, "heading": heading, "submit_label": "作成する", "kind": kind,
    })


@staff_required
@require_http_methods(["GET", "POST"])
def member_create(request):
    return _create(request, kind="member", form_class=MemberCreationForm, identifier="login_id",
                   role=RoleGrant.Role.SJ, action="account.member_created", heading="SJアカウントを追加")


@staff_required
@require_http_methods(["GET", "POST"])
def staff_create(request):
    return _create(request, kind="staff", form_class=StaffCreationForm, identifier="email",
                   role=RoleGrant.Role.STAFF, action="account.staff_created", heading="職員アカウントを追加")


# ---------- 変更 ----------

@staff_required
@require_http_methods(["GET", "POST"])
def account_edit(request, kind, account_id):
    staff = kind == "staff"
    account = get_object_or_404(_accounts(kind), pk=account_id)
    form = AccountEditForm(request.POST if request.method == "POST" else None, account=account, staff=staff)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            locked = get_object_or_404(_accounts(kind).select_for_update(), pk=account_id)
            locked.display_name = form.cleaned_data["display_name"]
            if staff:
                locked.email = form.cleaned_data["email"]
            else:
                locked.login_id = form.cleaned_data["login_id"]
            try:
                locked.save(update_fields=["display_name", "email" if staff else "login_id", "updated_at"])
            except IntegrityError:
                form.add_error("email" if staff else "login_id", "すでに使われています。")
            else:
                _log(request.user, locked, "account.updated")
                messages.success(request, f"「{locked.display_name}」のアカウント情報を変更しました。")
                return redirect("accounts:member_list")
    return render(request, "accounts/member_form.html", {
        "form": form, "heading": f"{KINDS[kind]['label']}アカウントの変更", "member": account,
        "submit_label": "変更を保存", "kind": kind,
    })


# ---------- 初期パスワードの再発行 ----------

def _reissue(request, kind, account_id):
    if kind == "staff" and str(account_id) == str(request.user.pk):
        # 自分のパスワードは「パスワード変更」で変える（再発行すると自分がログアウトしてしまう）
        raise Http404
    accounts = _accounts(kind)
    if request.method == "GET":
        account = get_object_or_404(accounts, pk=account_id, is_active=True)
        return _render_reissue(request, account, TemporaryPasswordForm(user=account), kind)

    with transaction.atomic():
        account = get_object_or_404(accounts.select_for_update(), pk=account_id, is_active=True)
        form = TemporaryPasswordForm(request.POST, user=account)
        if form.is_valid():
            password = form.cleaned_data["password1"]
            if check_password(password, account.password):
                form.add_error("password1", "現在と異なるパスワードを設定してください。")
            else:
                account.set_password(password)
                account.must_change_password = True
                account.session_version += 1
                account.save(update_fields=["password", "must_change_password", "session_version", "updated_at"])
                _log(request.user, account, "account.password_reissued")
                messages.success(request, f"「{account.display_name}」の初期パスワードを再発行しました。本人に伝えてください。")
                return redirect("accounts:member_list")
    return _render_reissue(request, account, form, kind)


def _render_reissue(request, account, form, kind):
    return render(request, "accounts/member_form.html", {
        "form": form, "heading": "初期パスワードの再発行", "member": account,
        "submit_label": "再発行する", "kind": kind,
    })


@staff_required
@require_http_methods(["GET", "POST"])
def member_reissue(request, member_id):
    return _reissue(request, "member", member_id)


@staff_required
@require_http_methods(["GET", "POST"])
def staff_reissue(request, account_id):
    return _reissue(request, "staff", account_id)


# ---------- 停止・再開 ----------

def _suspend(request, kind, account_id):
    accounts = _accounts(kind)
    if kind == "staff":
        if str(account_id) == str(request.user.pk):
            messages.error(request, "自分のアカウントは停止できません。ほかの職員に依頼してください。")
            return redirect("accounts:member_list")
    if request.method == "GET" or request.POST.get("confirm") != "stop":
        account = get_object_or_404(accounts, pk=account_id, is_active=True)
        return render(request, "accounts/member_suspend.html", {"member": account, "kind": kind,
                                                                 "kind_label": KINDS[kind]["label"]})

    with transaction.atomic():
        account = get_object_or_404(accounts.select_for_update(), pk=account_id)
        if account.is_active:
            if kind == "staff" and not managed_staff().filter(is_active=True).exclude(pk=account.pk).exists():
                messages.error(request, "利用中の職員アカウントが1つもなくなるため、停止できません。")
                return redirect("accounts:member_list")
            account.is_active = False
            account.session_version += 1
            account.save(update_fields=["is_active", "session_version", "updated_at"])
            _log(request.user, account, "account.member_suspended")
    messages.success(request, f"{KINDS[kind]['label']}アカウント「{account.display_name}」を停止しました。")
    return redirect("accounts:member_list")


@staff_required
@require_http_methods(["GET", "POST"])
def member_suspend(request, member_id):
    return _suspend(request, "member", member_id)


@staff_required
@require_http_methods(["GET", "POST"])
def staff_suspend(request, account_id):
    return _suspend(request, "staff", account_id)


@staff_required
@require_http_methods(["POST"])
def account_reactivate(request, kind, account_id):
    with transaction.atomic():
        account = get_object_or_404(_accounts(kind).select_for_update(), pk=account_id)
        if not account.is_active:
            account.is_active = True
            account.save(update_fields=["is_active", "updated_at"])
            _log(request.user, account, "account.member_reactivated")
    messages.success(request, f"「{account.display_name}」のアカウントを再開しました。以前のパスワードでログインできます。忘れている場合は初期パスワードを再発行してください。")
    return redirect("accounts:member_list")


@staff_required
@require_http_methods(["POST"])
def account_unlock(request, kind, account_id):
    """本人から「ログインできない」と連絡があったときに、ロックをすぐ解除する。"""
    account = get_object_or_404(_accounts(kind), pk=account_id)
    if login_lock.unlock(account):
        _log(request.user, account, "account.unlocked")
        messages.success(request, f"「{account.display_name}」のログインのロックを解除しました。すぐにログインできます。パスワードを忘れている場合は、初期パスワードを再発行してください。")
    else:
        messages.success(request, f"「{account.display_name}」はロックされていません（時間がたって自動で解除されたか、すでに解除されています）。")
    return redirect("accounts:member_list")
