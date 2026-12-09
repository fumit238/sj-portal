"""ポータルの更新（職員だけが使える）。

新しい版があるかを表示し、「更新する」でサーバーのパソコンの更新のタスクを起動する。
更新の間はポータルが1〜3分止まるため、画面は進み具合を確かめながら待ち、終わったら読み込み直す。
"""
from django.conf import settings
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils.dateparse import parse_datetime
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from portal.collaboration.models import AuditEvent

from . import updates
from .management_views import staff_required


PROGRESS_LABELS = {
    "queued": "更新を受け付けました",
    "downloading": "新しい版をダウンロードしています",
    "verifying": "ダウンロードしたファイルを確かめています",
    "installing": "新しい版に入れ替えています（この間、ポータルは開けません）",
    "rolling_back": "うまくいかなかったため、元の版に戻しています",
    "done": "更新が終わりました",
    "rolled_back": "更新できなかったため、元の版に戻しました",
    "error": "更新できませんでした",
    "stalled": "更新が途中で止まったようです",
}


def _progress_view(progress):
    if not progress:
        return None
    return {
        **progress,
        "label": PROGRESS_LABELS.get(progress.get("state"), progress.get("state")),
        "running": progress.get("state") in updates.RUNNING_STATES,
        "at_time": parse_datetime(progress.get("at", "")) if progress.get("at") else None,
    }


@staff_required
@never_cache
@require_http_methods(["GET", "POST"])
def portal_update(request):
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "check":
            state = updates.check_for_update()
            if state["error"]:
                messages.error(request, state["error"])
            elif updates.available_release(state):
                messages.success(request, f"新しい版 {state['release']['version']} があります。")
            else:
                messages.success(request, "今の版が最新です。")
        elif action == "start":
            release = updates.available_release()
            if release is None or release["version"] != request.POST.get("version"):
                messages.error(request, "更新する版が見つかりません。「今すぐ確かめる」を押してから、もう一度お試しください。")
            else:
                try:
                    updates.start_update(release, request.user)
                except updates.UpdateError as error:
                    messages.error(request, str(error))
                else:
                    AuditEvent.objects.create(
                        actor=request.user, action="portal.update_started",
                        metadata={"from": settings.APP_VERSION, "to": release["version"]},
                    )
        return redirect("accounts:portal_update")

    state = updates.read_check() or {}
    release = updates.available_release(state)
    return render(request, "accounts/portal_update.html", {
        "current_version": settings.APP_VERSION,
        "check": state,
        "checked_at": parse_datetime(state.get("checked_at", "")) if state.get("checked_at") else None,
        "release": release,
        "installable": updates.installable(release),
        "supported": updates.automatic_updates_supported(),
        "progress": _progress_view(updates.read_progress()),
        "repo_configured": bool(updates.repo()),
    })


@staff_required
@never_cache
@require_GET
def portal_update_status(request):
    """更新の進み具合（更新の画面が数秒ごとに確かめる）。"""
    request.portal_passive = True
    progress = _progress_view(updates.read_progress()) or {}
    return JsonResponse({
        "version": settings.APP_VERSION,
        "state": progress.get("state"),
        "label": progress.get("label"),
        "message": progress.get("message"),
        "running": bool(progress.get("running")),
    })
