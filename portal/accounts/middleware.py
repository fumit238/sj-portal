from django.contrib.auth import logout
from django.contrib.sessions.middleware import SessionMiddleware
from django.shortcuts import redirect
from django.utils.deprecation import MiddlewareMixin

from .sessions import SESSION_VERSION_KEY


class RequirePasswordChangeMiddleware(MiddlewareMixin):
    def process_view(self, request, view_func, view_args, view_kwargs):
        view_name = request.resolver_match.view_name
        if view_name in {"pwa_manifest", "pwa_worker", "robots_txt"}:
            return None
        user = request.user
        if not user.is_authenticated:
            return None
        if request.session.get(SESSION_VERSION_KEY) != user.session_version:
            logout(request)
            return redirect("accounts:login")
        if not user.must_change_password:
            return None
        if view_name in {"accounts:password_change", "accounts:logout"}:
            return None
        return redirect("accounts:password_change")


class NoIndexMiddleware:
    """学内専用のポータルを検索エンジンに載せないため、全レスポンスに X-Robots-Tag を付ける。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
        return response


class PortalSessionMiddleware(SessionMiddleware):
    """操作のたびにログインの期限を延ばす（SESSION_SAVE_EVERY_REQUEST）が、
    画面が自動で行う確認（通知の数など）では延ばさない。

    これをしないと、画面を開いたままにしておくだけで、いつまでも自動ログアウトされなくなる。
    """

    def process_response(self, request, response):
        if getattr(request, "portal_passive", False):
            return response
        return super().process_response(request, response)
