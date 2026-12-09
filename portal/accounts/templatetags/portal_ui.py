"""画面上部のメニュー（グローバルナビ）と、各分類の中のタブ（ローカルナビ）を組み立てる。

構成の考え方
- 上のバーには「大きな分類」だけを7つまで並べる（ホーム・予定・シフト・日報・仕事・連絡・管理）。
- 分類の中に画面が複数あるときは、ページ上部のタブで切り替える。
- 通知は「自分あての更新」なのでメニューには入れず、ヘッダー右上のベル（未読数つき）に置く。
"""

import re
from dataclasses import dataclass

from django import template
from django.conf import settings

from portal.accounts.models import RoleGrant
from portal.accounts.team_access import team_role


register = template.Library()

# 変更内容（CHANGELOG.md の書き方）のうち、太字 **…** と `…` だけを画面の形にする
_NOTE_MARKS = re.compile(r"\*\*(.+?)\*\*|`([^`]+)`")


@register.filter
def release_notes(text):
    """変更内容を、記号（** や `）を見せずに表示する。ほかの文字はすべてエスケープする。"""
    from django.utils.html import escape
    from django.utils.safestring import mark_safe

    parts, last = [], 0
    for found in _NOTE_MARKS.finditer(text or ""):
        parts.append(escape(found.string[last:found.start()]))
        bold, code = found.groups()
        parts.append(f"<strong>{escape(bold)}</strong>" if bold is not None else f"<code>{escape(code)}</code>")
        last = found.end()
    parts.append(escape((text or "")[last:]))
    return mark_safe("".join(parts))


@register.filter
def release_notes_plain(text):
    """小さな欄に出す短い変更内容（記号を取り除いた文字だけ）。"""
    return _NOTE_MARKS.sub(lambda found: found.group(1) or found.group(2), text or "")

STAFF = RoleGrant.Role.STAFF
SJ = RoleGrant.Role.SJ
BOTH = frozenset({STAFF, SJ})


@dataclass(frozen=True)
class Page:
    label: str
    route: str
    namespaces: tuple = ()           # この名前空間の画面ならこのタブを現在地にする
    routes: tuple = ()               # 追加でこのタブに属する画面
    exclude: tuple = ()              # 名前空間が同じでもこのタブに含めない画面
    roles: frozenset = BOTH
    description: str = ""            # スマホのメニューと、タブの補足に使う

    def matches(self, current, namespace):
        if current == self.route or current in self.routes:
            return True
        return namespace in self.namespaces and current not in self.exclude


@dataclass(frozen=True)
class Section:
    label: str
    pages: tuple
    roles: frozenset = BOTH


NOTIFICATION_ROUTES = (
    "announcements:notifications", "announcements:mark_notification_read", "announcements:mark_all_notifications_read",
)

SECTIONS = (
    Section("ホーム", (Page("ホーム", "home"),)),
    Section("予定", (Page("予定", "schedule:index", namespaces=("schedule",),
                        description="イベント・企画・締切・シフトをまとめたカレンダー"),)),
    Section("シフト", (
        Page("月間シフト", "shifts:month", description="誰がいつ入るかの一覧"),
        Page("自分の勤務希望", "shifts:mine", roles=frozenset({SJ}), description="入りたい日と時限を入力"),
        Page("時限の時刻", "shifts:periods", roles=frozenset({STAFF}), description="1限〜4限の開始・終了時刻（日報の時刻の自動入力に使う）"),
    )),
    Section("日報", (Page("日報", "reports:list", namespaces=("reports",), description="その日の業務と引き継ぎ"),)),
    Section("仕事", (
        Page("仕事分担表", "tasks:board", namespaces=("tasks",),
             exclude=("tasks:workload", "tasks:availability"), description="進行中の業務と担当者"),
        Page("担当状況", "tasks:workload", routes=("tasks:availability",), description="SJごとの担当件数と依頼受付"),
        Page("業務依頼", "work_requests:index", namespaces=("work_requests",), description="職員からSJへの仕事の依頼"),
        Page("企画一覧", "planning:index", namespaces=("planning",), description="イベントや企画の準備状況"),
    )),
    Section("連絡", (
        Page("お知らせ", "announcements:index", namespaces=("announcements",), exclude=NOTIFICATION_ROUTES,
             description="SJ全員への掲示。読むだけ（返信なし）"),
        Page("個別メッセージ", "messaging:index", namespaces=("messaging",),
             description="職員とSJの1対1のやり取り（どちらからでも送れる）"),
    )),
    Section("管理", (
        Page("アカウント管理", "accounts:member_list",
             routes=("accounts:member_create", "accounts:member_reissue", "accounts:member_suspend",
                     "accounts:staff_create", "accounts:staff_reissue", "accounts:staff_suspend",
                     "accounts:account_edit", "accounts:account_reactivate"),
             description="職員・SJアカウントの追加・変更・停止"),
        Page("ポータルの更新", "accounts:portal_update", description="新しい版の確認と更新"),
    ), roles=frozenset({STAFF})),
)


def _unread_notifications(user, role):
    from portal.collaboration.inbox import visible_notifications  # 循環 import を避ける

    return visible_notifications(user, role).filter(read_at__isnull=True).count()


@register.simple_tag(takes_context=True)
def portal_interface(context):
    user = context.get("user")
    if user is None or not user.is_authenticated or not user.is_active or user.must_change_password:
        return {}
    role = team_role(user)
    request = context.get("request")
    match = request.resolver_match if request else None
    current = match.view_name if match else None
    namespace = match.namespace if match else None
    labels = {STAFF: "職員", SJ: "SJ"}

    if role is None:
        # 役割のないアカウントには業務メニューを出さない
        home = {"label": "ホーム", "route": "home", "active": current == "home", "pages": [], "description": ""}
        return {"signed_in": True, "role_label": None, "sections": [home], "groups": [("", [home])],
                "local_pages": [], "unread_notifications": 0, "notifications_active": False,
                "help_active": current == "help", "session_seconds": settings.SESSION_COOKIE_AGE}

    sections = []
    local_pages = []
    for section in SECTIONS:
        if role not in section.roles:
            continue
        pages = [
            {"label": page.label, "route": page.route, "description": page.description,
             "active": page.matches(current, namespace)}
            for page in section.pages if role in page.roles
        ]
        active = any(page["active"] for page in pages)
        sections.append({
            "label": section.label, "route": pages[0]["route"], "active": active,
            "pages": pages if len(pages) > 1 else [],
            # 上のメニューにマウスを乗せたときの説明（何の画面か分かるように）
            "description": "・".join(page["label"] for page in pages) if len(pages) > 1 else pages[0]["description"],
        })
        if active and len(pages) > 1:
            local_pages = pages

    return {
        "signed_in": True,
        "role_label": labels.get(role),
        "sections": sections,
        # スマホのメニュー（分類ごとに、その中の画面を並べる）
        "groups": [
            (section["label"] if section["pages"] else "", section["pages"] or [section])
            for section in sections
        ],
        "local_pages": local_pages,
        "unread_notifications": _unread_notifications(user, role),
        "notifications_active": current in NOTIFICATION_ROUTES,
        "help_active": current == "help",
        "session_seconds": settings.SESSION_COOKIE_AGE,
        # 職員にだけ、右上に「更新」ボタンを出す（確かめた結果のファイルを読むだけ。GitHub には問い合わせない）
        **_update_state(role),
    }


def _update_state(role):
    if role != STAFF:
        return {"update_release": None, "update_running": False}
    from portal.accounts import updates  # 循環 import を避ける

    running = updates.update_running()
    return {"update_release": None if running else updates.available_release(), "update_running": running}


@register.simple_tag
def portal_site():
    """フッターとヘッダーに出す運用情報。値は settings（.env）で設定する。"""
    return {
        "organization": getattr(settings, "PORTAL_ORGANIZATION", "札幌大学 就職課"),
        "contact": getattr(settings, "PORTAL_CONTACT", ""),
        "version": getattr(settings, "PORTAL_VERSION", ""),
        # 画面のファイル（CSS・JS）の版。新しい版になったら古いファイルを使い続けないように URL に付ける
        "app_version": settings.APP_VERSION,
    }
