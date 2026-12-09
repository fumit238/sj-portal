
from django.conf import settings
from django.contrib.auth import get_user_model, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from django.contrib.auth.views import LoginView, PasswordChangeView
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone

from portal.announcements.access import home_announcement_context
from portal.collaboration.inbox import home_notification_context
from portal.reports.access import home_report_context
from portal.reports.finish import month_footprint
from portal.reports.models import ReportThanks
from portal.reports.reminders import home_report_reminder_context
from portal.shifts.home import ensure_shift_deadline_notice, home_shift_deadline_context, home_today_shift_context
from portal.shifts.schedule import home_shift_statuses
from portal.tasks.access import can_read_board, home_my_tasks_context, home_workload_context
from portal.work_requests.access import home_work_request_context

from . import login_lock, updates
from .management_access import can_manage_accounts
from .models import RoleGrant


class PortalLoginForm(AuthenticationForm):
    error_messages = {
        "invalid_login": "ログインIDまたはメールアドレスとパスワードを確認してください。",
        "inactive": "このアカウントは現在利用できません。",
        "locked": "ログインに続けて失敗したため、しばらくログインできません。{minutes}分ほど待ってから再度お試しください。就職課の職員にも知らせが届いています。急ぐ場合は職員に声をかけると、すぐに解除してもらえます。",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "ログインIDまたはメールアドレス"
        self.fields["username"].help_text = "SJは配布されたログインID、職員は登録したメールアドレスです。"
        self.fields["username"].error_messages["required"] = "ログインIDまたはメールアドレスを入力してください。"
        self.fields["password"].label = "パスワード"
        self.fields["password"].error_messages["required"] = "パスワードを入力してください。"

    def clean(self):
        identifier = self.cleaned_data.get("username")
        if login_lock.is_locked(identifier):
            raise self._locked_error()
        try:
            cleaned = super().clean()
        except ValidationError:
            started = login_lock.record_failure(identifier)
            if started:
                account = login_lock.account_for(identifier)
                if account:
                    login_lock.notify_staff(account, started)
                raise self._locked_error()
            raise
        login_lock.clear(identifier)
        return cleaned

    def _locked_error(self):
        minutes = max(1, settings.PORTAL_LOGIN_LOCK_SECONDS // 60)
        return ValidationError(self.error_messages["locked"].format(minutes=minutes), code="locked")


class JapanesePasswordChangeForm(PasswordChangeForm):
    error_messages = {
        "password_incorrect": "現在のパスワードが正しくありません。",
        "password_mismatch": "確認欄のパスワードが新しいパスワードと一致しません。",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["old_password"].label = "現在のパスワード"
        self.fields["old_password"].error_messages["required"] = "現在のパスワードを入力してください。"
        self.fields["new_password1"].label = "新しいパスワード"
        self.fields["new_password1"].error_messages["required"] = "新しいパスワードを入力してください。"
        self.fields["new_password2"].label = "新しいパスワード（確認）"
        self.fields["new_password2"].help_text = "新しいパスワードをもう一度入力してください。"
        self.fields["new_password2"].error_messages["required"] = "確認欄に新しいパスワードを入力してください。"


class PortalLoginView(LoginView):
    authentication_form = PortalLoginForm
    template_name = "accounts/login.html"


class PortalPasswordChangeView(PasswordChangeView):
    form_class = JapanesePasswordChangeForm
    template_name = "accounts/password_change.html"
    success_url = reverse_lazy("home")

    @transaction.atomic
    def form_valid(self, form):
        before = self.request.user
        user = get_user_model().objects.select_for_update().get(pk=before.pk)
        if (
            not user.is_active
            or user.session_version != before.session_version
            or user.password != before.password
        ):
            logout(self.request)
            return redirect("accounts:login")

        user.set_password(form.cleaned_data["new_password1"])
        user.must_change_password = False
        user.save(update_fields=["password", "must_change_password", "updated_at"])
        update_session_auth_hash(self.request, user)
        return HttpResponseRedirect(self.get_success_url())


def _thanks_this_month(user, today):
    return ReportThanks.objects.filter(
        report__author=user, created_at__date__gte=today.replace(day=1),
    ).count()


@login_required
def home(request):
    today = timezone.localdate()
    ensure_shift_deadline_notice(request.user)
    is_sj = RoleGrant.Role.SJ in set(request.user.role_grants.values_list("role", flat=True))
    staff = can_manage_accounts(request.user)
    return render(request, "accounts/home.html", {
        # 職員にだけ「新しい版があります」を出す（確かめた結果を読むだけ。GitHub には問い合わせない）
        "portal_update_release": updates.available_release() if staff else None,
        "portal_today": today,
        "thanks_this_month": _thanks_this_month(request.user, today),
        "footprint": month_footprint(request.user) if is_sj else None,
        "portal_weekday": "月火水木金土日"[today.weekday()],
        "show_account_management": staff,
        "shift_statuses": home_shift_statuses(request.user),
        "show_work_board": can_read_board(request.user),
        **home_report_context(request.user),
        **home_announcement_context(request.user),
        **home_notification_context(request.user),
        **home_work_request_context(request.user),
        **home_workload_context(request.user),
        **home_my_tasks_context(request.user),
        **home_today_shift_context(request.user),
        **home_report_reminder_context(request.user),
        **home_shift_deadline_context(request.user),
    })
