"""UX・権限レビューで追加した修正のテスト。"""

from datetime import timedelta
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from portal.tasks.models import MemberAvailability
from portal.work_requests.models import WorkRequest

from .models import RoleGrant


def _weekday_on_or_before(day):
    """土日なら直前の金曜日（月をまたぐ場合は次の月曜日）にする。シフト表は平日だけのため。"""
    candidate = day
    while candidate.weekday() >= 5:
        candidate -= timedelta(days=1)
    if candidate.month != day.month:
        candidate = day
        while candidate.weekday() >= 5:
            candidate += timedelta(days=1)
    return candidate


@contextmanager
def _weekday_today():
    day = _weekday_on_or_before(timezone.localdate())
    with patch("django.utils.timezone.localdate", return_value=day):
        yield day


class ReviewFixTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.password = "Test-only-review-Qz7k2"
        cls.staff = users.create_user(email="staff@example.org", display_name="職員A", must_change_password=False)
        cls.sj = users.create_user(login_id="sj01", display_name="SJ A", must_change_password=False, password=cls.password)
        cls.busy = users.create_user(login_id="sj02", display_name="SJ B", must_change_password=False)
        cls.no_role = users.create_user(email="reader@example.org", display_name="役割なし", must_change_password=False)
        RoleGrant.objects.create(user=cls.staff, role=RoleGrant.Role.STAFF, granted_by=cls.staff)
        for user in (cls.sj, cls.busy):
            RoleGrant.objects.create(user=user, role=RoleGrant.Role.SJ, granted_by=cls.staff)
        MemberAvailability.objects.create(user=cls.sj, status=MemberAvailability.Status.AVAILABLE)
        MemberAvailability.objects.create(user=cls.busy, status=MemberAvailability.Status.PAUSED)

    # ---- 閲覧範囲 ----
    def test_account_without_role_cannot_read_reports_or_shift_preferences(self):
        self.client.force_login(self.no_role)
        self.assertEqual(self.client.get(reverse("reports:list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("shifts:month")).status_code, 403)
        forbidden = self.client.get(reverse("reports:list"))
        self.assertContains(forbidden, "この画面は利用できません", status_code=403)

    def test_team_members_still_read_reports(self):
        for user in (self.staff, self.sj):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("reports:list")).status_code, 200)
            self.assertEqual(self.client.get(reverse("shifts:month")).status_code, 200)

    # ---- 検索エンジン対策 ----
    def test_pages_are_not_indexed(self):
        login = self.client.get(reverse("accounts:login"))
        self.assertEqual(login.headers["X-Robots-Tag"], "noindex, nofollow")
        self.assertContains(login, '<meta name="robots" content="noindex, nofollow">')
        robots = self.client.get("/robots.txt")
        self.assertContains(robots, "Disallow: /")

    def test_missing_page_uses_portal_layout(self):
        self.client.force_login(self.sj)
        self.assertContains(self.client.get("/no-such-page/"), "ページが見つかりません", status_code=404)

    # ---- ログイン試行回数の制限 ----
    @override_settings(PORTAL_LOGIN_MAX_FAILURES=3, PORTAL_LOGIN_LOCK_SECONDS=600)
    def test_login_is_locked_after_repeated_failures(self):
        cache.clear()
        url = reverse("accounts:login")
        for _ in range(3):
            self.client.post(url, {"username": "sj01", "password": "wrong-password"})
        locked = self.client.post(url, {"username": "sj01", "password": self.password})
        self.assertContains(locked, "しばらくログインできません")
        self.assertNotIn("_auth_user_id", self.client.session)
        cache.clear()
        self.assertEqual(self.client.post(url, {"username": "sj01", "password": self.password}).status_code, 302)

    @override_settings(PORTAL_LOGIN_MAX_FAILURES=3, PORTAL_LOGIN_LOCK_SECONDS=900)
    def test_lock_notifies_staff_once_and_staff_can_unlock(self):
        from portal.collaboration.models import AuditEvent, Notification

        cache.clear()
        url = reverse("accounts:login")
        for attempt in range(5):
            response = self.client.post(url, {"username": " SJ01 ", "password": "wrong-password"})
        self.assertContains(response, "職員にも知らせが届いています")
        # 職員にだけ1回通知される（何度失敗しても、1回のロックにつき1件）
        self.assertEqual(Notification.objects.filter(kind=Notification.Kind.ACCOUNT_LOCKED).count(), 1)
        notice = Notification.objects.get(kind=Notification.Kind.ACCOUNT_LOCKED)
        self.assertEqual((notice.recipient, notice.target_id), (self.staff, self.sj.pk))
        self.assertTrue(AuditEvent.objects.filter(action="account.locked", subject_user=self.sj).exists())

        # 存在しないIDでロックされても、誰にも通知しない
        for _ in range(3):
            self.client.post(url, {"username": "no-such-user", "password": "wrong-password"})
        self.assertEqual(Notification.objects.filter(kind=Notification.Kind.ACCOUNT_LOCKED).count(), 1)

        self.client.force_login(self.staff)
        inbox = self.client.get(reverse("announcements:notifications"))
        self.assertContains(inbox, "SJ Aさんがログインできなくなりました")
        self.assertContains(inbox, f"#account-{self.sj.pk}")
        self.assertContains(self.client.get(reverse("home")), "通知一覧（未読 1 件）")
        accounts = self.client.get(reverse("accounts:member_list"))
        self.assertContains(accounts, "ログインのロック中")
        unlock = reverse("accounts:account_unlock", args=["member", self.sj.pk])
        self.assertContains(accounts, unlock)

        # SJ は解除できない
        self.client.force_login(self.busy)
        self.assertEqual(self.client.post(unlock).status_code, 403)
        self.assertNotContains(self.client.get(reverse("announcements:notifications")), "ログインできなくなりました")

        self.client.force_login(self.staff)
        done = self.client.post(unlock, follow=True)
        self.assertContains(done, "ロックを解除しました")
        self.assertNotContains(done, "ログインのロック中")
        self.assertTrue(AuditEvent.objects.filter(action="account.unlocked", subject_user=self.sj, actor=self.staff).exists())
        self.client.logout()
        self.assertEqual(self.client.post(url, {"username": "sj01", "password": self.password}).status_code, 302)

    # ---- 職員：誰に頼むか → 依頼 ----
    def test_workload_is_in_menu_and_links_to_prefilled_request(self):
        self.client.force_login(self.staff)
        workload = self.client.get(reverse("tasks:workload"))
        self.assertContains(workload, 'href="/tasks/workload/" aria-current="page"')
        create = reverse("work_requests:create")
        self.assertContains(workload, f"{create}?recipient={self.sj.pk}")
        self.assertNotContains(workload, f"{create}?recipient={self.busy.pk}")
        rows = workload.context["rows"]
        self.assertEqual(rows[0].member, self.sj)  # 依頼可 が 受付停止 より先

        form = self.client.get(f"{create}?recipient={self.sj.pk}")
        self.assertContains(form, f'<option value="{self.sj.pk}" selected>')
        self.assertContains(form, "SJ A（sj01）｜依頼可・主担当0件")

    def test_staff_home_suggests_available_members(self):
        self.client.force_login(self.staff)
        home = self.client.get(reverse("home"))
        self.assertContains(home, "依頼できそうなSJ")
        self.assertContains(home, f"?recipient={self.sj.pk}")
        self.assertNotContains(home, f"?recipient={self.busy.pk}")

    def test_create_can_send_in_one_step(self):
        self.client.force_login(self.staff)
        key = uuid4()
        response = self.client.post(reverse("work_requests:create"), {
            "recipient": self.sj.pk, "share_title": "説明会の受付", "private_detail": "13時から受付をお願いします。",
            "submission_key": key, "action": "send",
        })
        item = WorkRequest.objects.get(pk=key)
        self.assertRedirects(response, reverse("work_requests:detail", args=[item.pk]))
        self.assertEqual(item.status, WorkRequest.Status.PENDING)
        self.assertIsNotNone(item.sent_at)

    def test_create_without_send_keeps_a_draft(self):
        self.client.force_login(self.staff)
        key = uuid4()
        self.client.post(reverse("work_requests:create"), {
            "recipient": self.sj.pk, "share_title": "資料の印刷", "private_detail": "50部",
            "submission_key": key, "action": "draft",
        })
        self.assertEqual(WorkRequest.objects.get(pk=key).status, WorkRequest.Status.DRAFT)

    # ---- 職員どうしの業務依頼の閲覧（方針C：本文も含めて職員全員が読める） ----
    def test_other_staff_can_read_but_not_operate_sent_requests(self):
        other_staff = get_user_model().objects.create_user(
            email="other@example.org", display_name="職員B", must_change_password=False,
        )
        RoleGrant.objects.create(user=other_staff, role=RoleGrant.Role.STAFF, granted_by=self.staff)
        sent = WorkRequest.objects.create(
            requester=self.staff, recipient=self.sj, share_title="名簿の確認", private_detail="本文も職員なら読める",
            status=WorkRequest.Status.PENDING, sent_at=timezone.now(),
        )
        draft = WorkRequest.objects.create(
            requester=self.staff, recipient=self.sj, share_title="下書きの依頼", private_detail="まだ送っていない",
        )
        self.client.force_login(other_staff)
        detail = self.client.get(reverse("work_requests:detail", args=[sent.pk]))
        self.assertContains(detail, "本文も職員なら読める")
        self.assertContains(detail, "閲覧のみできます")
        self.assertNotContains(detail, reverse("work_requests:act", args=[sent.pk]))
        self.assertEqual(self.client.get(reverse("work_requests:detail", args=[draft.pk])).status_code, 404)
        listing = self.client.get(reverse("work_requests:index") + "?scope=all")
        self.assertContains(listing, "名簿の確認")
        self.assertNotContains(listing, "下書きの依頼")
        self.assertNotContains(self.client.get(reverse("work_requests:index")), "名簿の確認")
        cancel = self.client.post(reverse("work_requests:act", args=[sent.pk]), {"action": "cancel", "version": sent.version})
        self.assertEqual(cancel.status_code, 404)

    # ---- 上部メニューとタブ ----
    def test_global_nav_and_local_tabs(self):
        self.client.force_login(self.staff)
        workload = self.client.get(reverse("tasks:workload"))
        self.assertContains(workload, 'class="portal-global-nav"')
        # 上のバーは「仕事」が現在地（アイコンと説明つき）
        self.assertRegex(workload.content.decode(), r'href="/tasks/" aria-current="page"[^>]*>(<svg.*?</svg>)?<span>仕事</span></a>')
        self.assertContains(workload, 'class="portal-local-nav"')
        self.assertContains(workload, 'href="/tasks/workload/" aria-current="page">担当状況</a>')
        self.assertNotContains(workload, 'href="/tasks/" aria-current="page">仕事分担表</a>')
        notifications = self.client.get(reverse("announcements:notifications"))
        self.assertContains(notifications, 'class="portal-bell" href="/announcements/notifications/" aria-current="page"')
        self.assertNotRegex(notifications.content.decode(), r'aria-current="page"[^>]*>(<svg.*?</svg>)?<span>連絡</span>')
        self.client.force_login(self.sj)
        self.assertNotContains(self.client.get(reverse("home")), reverse("accounts:member_list"))

    # ---- 連絡：以前に作られた特定のSJへのお知らせも「お知らせ」に出る ----
    def test_individual_announcement_is_listed_under_announcements(self):
        from portal.announcements.models import Announcement

        self.client.force_login(self.staff)
        legacy = Announcement.objects.create(author=self.staff, target_recipient=self.sj, title="面談ブースの担当", body="本文")
        self.client.post(reverse("announcements:publish", args=[legacy.pk]), {"version": 1})
        self.client.force_login(self.sj)
        listing = self.client.get(reverse("announcements:index"))
        self.assertContains(listing, "面談ブースの担当")
        self.assertContains(listing, "あなた宛て")
        self.assertContains(self.client.get(reverse("home")), "お知らせ（未読 1 件）")
        self.client.force_login(self.busy)
        self.assertNotContains(self.client.get(reverse("announcements:index")), "面談ブースの担当")

    def test_mark_all_notifications_read(self):
        self.test_individual_announcement_is_listed_under_announcements()
        self.client.force_login(self.sj)
        self.assertContains(self.client.get(reverse("home")), "通知一覧（未読 1 件）")
        response = self.client.post(reverse("announcements:mark_all_notifications_read"))
        self.assertRedirects(response, reverse("announcements:notifications"))
        self.assertNotContains(self.client.get(reverse("home")), "通知一覧（未読")

    # ---- 連絡：SJ から職員へ個別メッセージを始められる ----
    def test_sj_can_start_message_to_staff_only(self):
        from portal.messaging.models import Conversation

        self.client.force_login(self.sj)
        start = reverse("messaging:start")
        page = self.client.get(start)
        self.assertContains(page, "宛先の職員")
        self.assertContains(page, "職員A")
        self.assertNotContains(page, "SJ B")
        refused = self.client.post(start, {"recipient": self.busy.pk, "body": "相談です", "client_key": uuid4()})
        self.assertContains(refused, "有効な職員を選んでください。")
        sent = self.client.post(start, {"recipient": self.staff.pk, "body": "シフトの相談です", "client_key": uuid4()})
        conversation = Conversation.objects.get()
        self.assertRedirects(sent, reverse("messaging:detail", args=[conversation.pk]))
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("home")), "通知一覧（未読 1 件）")
        self.assertContains(self.client.get(reverse("messaging:detail", args=[conversation.pk])), "シフトの相談です")

    # ---- 日報の書き忘れ防止 ----
    def _shift(self, user, day):
        from portal.shifts.models import ShiftPeriod, ShiftPreference, ShiftSlot

        slot, _ = ShiftSlot.objects.get_or_create(shift_date=day, period=ShiftPeriod.objects.filter(active=True).first())
        return ShiftPreference.objects.create(slot=slot, user=user)

    def test_missing_reports_are_listed_until_written(self):
        from portal.reports.models import DailyReport

        today = timezone.localdate()
        worked, reported, old = today - timedelta(days=1), today - timedelta(days=2), today - timedelta(days=30)
        for day in (worked, reported, old, today):
            self._shift(self.sj, day)
        DailyReport.objects.create(
            author=self.sj, work_date=reported, work_summary="済み", submission_key=uuid4(),
            reference_started_at=timezone.now(), reference_ended_at=timezone.now() + timedelta(hours=1),
        )
        self.client.force_login(self.sj)
        home = self.client.get(reverse("home"))
        self.assertContains(home, "未提出の日報（1 件）")
        self.assertContains(home, f"{reverse('reports:create')}?date={worked.isoformat()}")
        self.assertNotContains(home, f"?date={reported.isoformat()}")
        self.assertNotContains(home, f"?date={old.isoformat()}")   # 2週間より前は対象外
        self.assertNotContains(home, f"?date={today.isoformat()}")  # 当日は対象外
        form = self.client.get(f"{reverse('reports:create')}?date={worked.isoformat()}")
        self.assertContains(form, f'value="{worked.isoformat()}"')

        self.client.force_login(self.staff)
        staff_home = self.client.get(reverse("home"))
        self.assertContains(staff_home, "日報が未提出のSJ")
        self.assertContains(staff_home, "1 日分")

    def test_day_marked_absent_is_not_counted_as_missing(self):
        from portal.reports.models import AbsenceDay

        today = timezone.localdate()
        absent, missing, not_shift = (today - timedelta(days=n) for n in (1, 2, 3))
        for day in (absent, missing):
            self._shift(self.sj, day)
        self.client.force_login(self.sj)
        self.assertContains(self.client.get(reverse("home")), "未提出の日報（2 件）")

        marked = self.client.post(reverse("reports:absence"), {"date": absent.isoformat()}, follow=True)
        self.assertContains(marked, "「出勤しなかった日」にしました")
        self.assertContains(marked, "未提出の日報（1 件）")
        self.assertNotContains(marked, f"?date={absent.isoformat()}")
        self.assertContains(marked, f"?date={missing.isoformat()}")

        # シフトのない日・未来の日・同じ日の二重申告・日付の誤りは受け付けない
        for value in (not_shift.isoformat(), (today + timedelta(days=1)).isoformat(), absent.isoformat(), "x"):
            refused = self.client.post(reverse("reports:absence"), {"date": value}, follow=True)
            self.assertContains(refused, "「出勤しなかった日」にできません")
        self.assertEqual(AbsenceDay.objects.filter(user=self.sj).count(), 1)
        self.assertEqual(self.client.get(reverse("reports:absence")).status_code, 405)

        # 職員：未提出は1日分だけ。申告された日は別に表示される
        self.client.force_login(self.staff)
        staff_home = self.client.get(reverse("home"))
        self.assertContains(staff_home, "1 日分")
        self.assertContains(staff_home, "出勤しなかったと申告された日")
        self.assertEqual(self.client.post(reverse("reports:absence"), {"date": missing.isoformat()}).status_code, 403)

    # ---- 使い方・近道・今日の表示 ----
    def test_help_page_lists_tasks_for_each_role_and_links_work(self):
        self.assertRedirects(self.client.get(reverse("help")), f"{reverse('accounts:login')}?next={reverse('help')}")
        for user, expected, hidden in (
            (self.sj, "翌月の勤務希望を入力する", "SJに仕事を依頼する"),
            (self.staff, "SJに仕事を依頼する", "翌月の勤務希望を入力する"),
        ):
            self.client.force_login(user)
            page = self.client.get(reverse("help"))
            self.assertContains(page, expected)
            self.assertNotContains(page, hidden)
            self.assertContains(page, "困ったとき")
            self.assertContains(page, 'aria-current="page"')  # ヘッダーの「使い方」が現在地になる
            for link in page.context["groups"]:
                for item in link[1]:
                    self.assertIn(self.client.get(item["url"]).status_code, (200, 302), item["want"])
            self.assertContains(self.client.get(reverse("home")), "よく使う操作")

    def test_shift_tables_mark_today(self):
        # シフト表は平日だけなので、「今日」を平日に固定して確かめる
        with _weekday_today() as today:
            self.client.force_login(self.sj)
            for route in ("shifts:month", "shifts:mine"):
                page = self.client.get(reverse(route))
                self.assertContains(page, 'id="shift-today"')
                self.assertContains(page, 'id="shift-today-day"')
                self.assertContains(page, "今日（")
            other = self.client.get(reverse("shifts:month") + "?month=" + (today.replace(day=1) + timedelta(days=40)).strftime("%Y-%m"))
            self.assertNotContains(other, 'id="shift-today"')

    # ---- 勤務希望の締切 ----
    @override_settings(PORTAL_SHIFT_DEADLINE_DAY=31)
    def test_shift_deadline_is_clamped_to_month_end_and_flags_missing(self):
        from datetime import date

        from portal.shifts.home import deadline_for, deadline_state

        self.assertEqual(deadline_for(date(2026, 3, 1)), date(2026, 2, 28))
        self.assertEqual(deadline_state(date(2026, 3, 1), "未入力", today=date(2026, 3, 1)), "overdue")
        self.assertEqual(deadline_state(date(2026, 3, 1), "未入力", today=date(2026, 2, 26)), "soon")
        self.assertEqual(deadline_state(date(2026, 3, 1), "入力済み", today=date(2026, 3, 1)), "")
        self.client.force_login(self.sj)
        self.assertContains(self.client.get(reverse("home")), "分の締切")
        self.client.force_login(self.staff)
        staff_home = self.client.get(reverse("home"))
        self.assertContains(staff_home, "未入力：")
        self.assertContains(staff_home, "SJ A")

    # ---- 入力欄の項目名に「:」を付けない ----
    def test_form_labels_have_no_colon(self):
        login = self.client.get(reverse("accounts:login"))
        self.assertContains(login, ">パスワード</label>")
        self.assertNotContains(login, "パスワード:</label>")
        self.client.force_login(self.staff)
        form = self.client.get(reverse("work_requests:create"))
        self.assertContains(form, ">依頼内容</label>")
        self.assertNotContains(form, ":</label>")

    # ---- 職員のホーム：読まれていないお知らせ ----
    def test_staff_home_lists_announcements_not_yet_read(self):
        from portal.announcements.models import Announcement

        self.client.force_login(self.staff)
        notice = Announcement.objects.create(author=self.staff, title="窓口閉室のお知らせ", body="本文")
        self.client.post(reverse("announcements:publish", args=[notice.pk]), {"version": 1})
        home = self.client.get(reverse("home"))
        self.assertContains(home, "読まれていないお知らせ（1 件）")
        self.assertContains(home, "未読 2 人／2 人")
        self.assertContains(home, "SJ A、SJ B")
        self.assertNotContains(home, ">お知らせ</a></li>")  # 職員には件数の出ない「お知らせ」を出さない

        for member in (self.sj, self.busy):
            self.client.force_login(member)
            self.client.get(reverse("announcements:detail", args=[notice.pk]))
        self.client.force_login(self.staff)
        home = self.client.get(reverse("home"))
        self.assertContains(home, "読まれていないお知らせ（0 件）")
        self.assertContains(home, "全員が読んでいます")

    # ---- 日報の検索 ----
    def test_report_search_by_words_author_and_period(self):
        from portal.reports.models import DailyReport

        today = timezone.localdate()

        def report(author, days_ago, summary, handover=""):
            return DailyReport.objects.create(
                author=author, work_date=today - timedelta(days=days_ago), work_summary=summary, handover=handover,
                submission_key=uuid4(), reference_started_at=timezone.now(), reference_ended_at=timezone.now() + timedelta(hours=1),
            )

        report(self.sj, 1, "企業説明会の受付", "名簿は棚にあります")
        report(self.busy, 3, "企業説明会の片付け")
        report(self.sj, 10, "求人票の整理")
        self.client.force_login(self.staff)
        url = reverse("reports:list")

        def found(**params):
            response = self.client.get(url, params)
            return {row.work_summary for row in response.context["reports"]}

        self.assertEqual(found(q="説明会"), {"企業説明会の受付", "企業説明会の片付け"})
        self.assertEqual(found(q="説明会 名簿"), {"企業説明会の受付"})  # 空白区切りはすべて含むもの
        self.assertEqual(found(author=self.busy.pk), {"企業説明会の片付け"})
        self.assertEqual(found(date_from=(today - timedelta(days=5)).isoformat()), {"企業説明会の受付", "企業説明会の片付け"})
        self.assertEqual(found(date_to=(today - timedelta(days=5)).isoformat()), {"求人票の整理"})
        self.assertContains(self.client.get(url, {"q": "説明会"}), "条件に合う日報：2 件")
        self.assertContains(self.client.get(url, {"q": "存在しない言葉"}), "条件に合う日報はありません")
        bad = self.client.get(url, {"date_from": today.isoformat(), "date_to": (today - timedelta(days=1)).isoformat()})
        self.assertContains(bad, "「まで」の日付は「から」の日付以降にしてください。")
        paged = self.client.get(url, {"q": "説明会", "page": "1"})
        self.assertEqual(paged.context["querystring"], "q=%E8%AA%AC%E6%98%8E%E4%BC%9A&")

    # ---- ポータルのアドレス（掲示用） ----
    def test_portal_address_page_is_for_the_server_pc_or_staff(self):
        from unittest.mock import patch

        url = reverse("portal_address")
        with patch("portal.accounts.address.lan_addresses", return_value=["192.168.10.23"]), \
             patch("portal.accounts.address.wifi_names", return_value=[]):
            other_pc = {"REMOTE_ADDR": "192.168.10.50"}
            self.assertEqual(self.client.get(url, **other_pc).status_code, 403)   # ほかのパソコン・未ログイン
            self.client.force_login(self.sj)
            self.assertEqual(self.client.get(url, **other_pc).status_code, 403)   # SJ
            self.client.force_login(self.staff)
            page = self.client.get(url, **other_pc)                             # 職員
            self.assertContains(page, "http://192.168.10.23:8000/")
            self.assertContains(page, "<svg")                                    # QRコード
            self.client.logout()
            self.assertContains(self.client.get(url, REMOTE_ADDR="127.0.0.1"), "http://192.168.10.23:8000/")  # サーバーのパソコン
        with patch("portal.accounts.address.lan_addresses", return_value=[]):
            self.assertContains(self.client.get(url, REMOTE_ADDR="127.0.0.1"), "ネットワークにつながっていない")

    def test_portal_address_shows_wifi_name_or_wired_note(self):
        from unittest.mock import patch

        url = reverse("portal_address")
        with patch("portal.accounts.address.lan_addresses", return_value=["192.168.10.23"]):
            with patch("portal.accounts.address.wifi_names", return_value=["Campus-WiFi"]):
                page = self.client.get(url, REMOTE_ADDR="127.0.0.1")
                self.assertContains(page, "まず、Wi-Fi「<strong>Campus-WiFi</strong>」につないでください。")
                self.assertContains(page, "開ける Wi-Fi")
            with patch("portal.accounts.address.wifi_names", return_value=[]):
                page = self.client.get(url, REMOTE_ADDR="127.0.0.1")
                self.assertContains(page, "有線LAN（または Wi-Fi の名前を読み取れませんでした）")
                self.assertNotContains(page, "まず、Wi-Fi")

    def test_wifi_names_reads_ssid_but_not_bssid(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from portal.accounts import address

        output = (
            "    名前                   : Wi-Fi\r\n"
            "    状態                   : 接続されました\r\n"
            "    SSID                   : Campus-WiFi\r\n"
            "    BSSID                  : aa:bb:cc:dd:ee:ff\r\n"
            "    プロファイル           : Campus-WiFi\r\n"
        ).encode("cp932")
        with patch.object(address.sys, "platform", "win32"), \
             patch.object(address.subprocess, "run", return_value=SimpleNamespace(stdout=output)):
            self.assertEqual(address.wifi_names(), ["Campus-WiFi"])
        # 日本語の Wi-Fi 名：画面の文字コードが UTF-8 でも Shift_JIS でも文字化けしない
        japanese = "    SSID                   : 就職課WiFi\r\n"
        for encoding in ("utf-8", "cp932"):
            with patch.object(address.sys, "platform", "win32"), \
                 patch.object(address.subprocess, "run", return_value=SimpleNamespace(stdout=japanese.encode(encoding))):
                self.assertEqual(address.wifi_names(), ["就職課WiFi"], encoding)
        with patch.object(address.sys, "platform", "win32"), \
             patch.object(address.subprocess, "run", side_effect=OSError("netsh missing")):
            self.assertEqual(address.wifi_names(), [])
        with patch.object(address.sys, "platform", "linux"):
            self.assertEqual(address.wifi_names(), [])

    # ---- ホーム：自分の担当業務 ----
    def test_sj_home_lists_own_open_tasks(self):
        from portal.tasks.models import Task, TaskAssignment

        open_task = Task.objects.create(created_by=self.sj, title="名簿の整理", due_date=timezone.localdate())
        done_task = Task.objects.create(created_by=self.sj, title="終わった作業", status=Task.Status.DONE)
        for task in (open_task, done_task):
            TaskAssignment.objects.create(task=task, user=self.sj, role=TaskAssignment.Role.PRIMARY)
        self.client.force_login(self.sj)
        home = self.client.get(reverse("home"))
        self.assertContains(home, "自分の担当業務")
        self.assertContains(home, "名簿の整理")
        self.assertNotContains(home, "終わった作業")
        self.assertContains(home, "今日のシフト")

    # ---- SJ：返答が必要な依頼がホームに残る ----
    def test_sj_home_lists_requests_awaiting_reply_until_answered(self):
        item = WorkRequest.objects.create(
            requester=self.staff, recipient=self.sj, share_title="面接会の資料", private_detail="非公開の本文",
            status=WorkRequest.Status.PENDING, sent_at=timezone.now(),
            reply_due_at=timezone.now() + timedelta(hours=3),
        )
        self.client.force_login(self.sj)
        home = self.client.get(reverse("home"))
        self.assertContains(home, "返答が必要な依頼（1 件）")
        self.assertContains(home, reverse("work_requests:detail", args=[item.pk]))
        self.assertContains(home, "期限まで24時間以内")
        self.assertNotContains(home, "非公開の本文")

        # 詳細を開いて通知が既読になっても、返答するまではホームに残る
        self.client.get(reverse("work_requests:detail", args=[item.pk]))
        self.assertContains(self.client.get(reverse("home")), "返答が必要な依頼（1 件）")

    # ---- 印刷・スプレッドシートで保存・ありがとう ----
    def _report(self, author, summary, days_ago=1, handover=""):
        from portal.reports.models import DailyReport

        return DailyReport.objects.create(
            author=author, work_date=timezone.localdate() - timedelta(days=days_ago), work_summary=summary,
            handover=handover, submission_key=uuid4(),
            reference_started_at=timezone.now(), reference_ended_at=timezone.now() + timedelta(hours=1),
        )

    @staticmethod
    def _xlsx_text(response):
        import io
        import zipfile

        with zipfile.ZipFile(io.BytesIO(response.content)) as book:
            names = set(book.namelist())
            assert {"[Content_Types].xml", "xl/workbook.xml", "xl/styles.xml", "xl/worksheets/sheet1.xml"} <= names
            return book.read("xl/worksheets/sheet1.xml").decode("utf-8")

    def test_shift_month_can_be_printed_and_saved_as_excel_table(self):
        day = _weekday_on_or_before(timezone.localdate())
        self._shift(self.sj, day)
        self.client.force_login(self.staff)
        page = self.client.get(reverse("shifts:month"))
        self.assertContains(page, "data-print")
        self.assertContains(page, "印刷する")
        self.assertContains(page, "Excel で保存")
        self.assertContains(self.client.get(reverse("shifts:month"), {"month": f"{day:%Y-%m}"}), f"{reverse('shifts:export')}?month={day:%Y-%m}")
        export = self.client.get(reverse("shifts:export"), {"month": f"{day:%Y-%m}"})  # 平日の日付の月
        self.assertEqual(export["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn(".xlsx", export["Content-Disposition"])
        sheet = self._xlsx_text(export)
        # 画面と同じ「勤務枠 × 日付」の表になっている
        self.assertIn(">勤務枠<", sheet)
        self.assertIn(f">{day.month}/{day.day}（", sheet)
        self.assertIn("SJ A", sheet)
        self.assertIn('orientation="landscape"', sheet)
        self.client.force_login(self.no_role)
        self.assertEqual(self.client.get(reverse("shifts:export")).status_code, 403)

    def test_reports_export_follows_search_and_keeps_text_as_text(self):
        self._report(self.sj, "=HYPERLINK(\"http://example.com\")", handover="名簿は棚")
        self._report(self.busy, "求人票の整理", days_ago=2)
        self.client.force_login(self.staff)
        sheet = self._xlsx_text(self.client.get(reverse("reports:export"), {"author": self.sj.pk}))
        self.assertIn(">出勤日<", sheet)
        self.assertIn("条件：氏名「SJ A」", sheet)
        # 文字列として書き込む（数式にはしない）
        self.assertIn('t="inlineStr"><is><t xml:space="preserve">=HYPERLINK', sheet)
        self.assertNotIn("<f>", sheet)
        self.assertNotIn("求人票の整理", sheet)
        self.assertIn("求人票の整理", self._xlsx_text(self.client.get(reverse("reports:export"))))
        listing = self.client.get(reverse("reports:list"), {"author": self.sj.pk})
        self.assertContains(listing, f"{reverse('reports:export')}?author={self.sj.pk}")
        bad = self.client.get(reverse("reports:export"), {"date_from": "2026-05-02", "date_to": "2026-05-01"})
        self.assertEqual(bad.status_code, 302)
        self.client.force_login(self.no_role)
        self.assertEqual(self.client.get(reverse("reports:export")).status_code, 403)

    def test_thanks_on_report_notifies_author_and_can_be_undone(self):
        from portal.collaboration.models import Notification

        report = self._report(self.sj, "企業説明会の受付")
        url = reverse("reports:thank", args=[report.pk])
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("reports:detail", args=[report.pk])), 'aria-pressed="false"')
        self.client.post(url)
        self.client.post(url)  # 取り消し
        self.client.post(url)  # もう一度
        detail = self.client.get(reverse("reports:detail", args=[report.pk]))
        self.assertContains(detail, 'aria-pressed="true"')
        self.assertContains(detail, "ありがとう 1：職員A")
        self.assertEqual(Notification.objects.filter(recipient=self.sj, kind=Notification.Kind.REPORT_THANKED).count(), 1)
        self.assertContains(self.client.get(reverse("reports:list")), "ありがとう 1")

        self.client.force_login(self.sj)
        self.assertEqual(self.client.post(url).status_code, 403)  # 自分の日報には押せない
        notices = self.client.get(reverse("announcements:notifications"))
        self.assertContains(notices, "の日報に「ありがとう」が届きました")
        self.assertContains(self.client.get(reverse("home")), "今月、日報に「ありがとう」が 1 件届いています。")
        self.client.get(reverse("reports:detail", args=[report.pk]))
        self.assertFalse(Notification.objects.filter(recipient=self.sj, read_at__isnull=True, kind=Notification.Kind.REPORT_THANKED).exists())
        self.client.force_login(self.busy)
        self.assertNotContains(self.client.get(reverse("announcements:notifications")), "ありがとう」が届きました")

    # ---- 1.8：書きかけの保存・前後の日報・仕事終わりの表示・先月と同じ曜日 ----
    def test_report_form_keeps_draft_and_finish_panel_clears_it(self):
        self.client.force_login(self.sj)
        form = self.client.get(reverse("reports:create"))
        self.assertContains(form, f'data-draft="report:{self.sj.pk}:new"')
        self.assertContains(form, "書きかけは、このブラウザーに自動で保存されます")
        today = timezone.localdate()
        self._shift(self.sj, today + timedelta(days=1))
        response = self.client.post(reverse("reports:create"), {
            "work_date": today.isoformat(), "start_time": "13:00", "end_time": "16:30",
            "work_summary": "求人票の整理", "handover": "", "submission_key": str(uuid4()),
        }, follow=True)
        self.assertContains(response, "今日もお疲れさまでした")
        self.assertContains(response, "3時間30分")
        self.assertContains(response, f'data-draft-clear="report:{self.sj.pk}:new:{today.isoformat()}"')
        self.assertContains(response, "ログアウトして終わる")
        # もう一度開いたときは出さない
        again = self.client.get(response.redirect_chain[-1][0])
        self.assertNotContains(again, "今日もお疲れさまでした")
        self.assertNotContains(again, "data-draft-clear")

    def test_report_detail_links_to_newer_and_older_reports(self):
        old = self._report(self.sj, "古い日報", days_ago=3)
        middle = self._report(self.busy, "真ん中の日報", days_ago=2)
        new = self._report(self.sj, "新しい日報", days_ago=1)
        self.client.force_login(self.staff)
        page = self.client.get(reverse("reports:detail", args=[middle.pk]))
        self.assertContains(page, reverse("reports:detail", args=[new.pk]))
        self.assertContains(page, reverse("reports:detail", args=[old.pk]))
        self.assertContains(page, "新しい日報")
        self.assertContains(page, "古い日報")

    def test_copy_previous_month_pattern_without_saving(self):
        from portal.shifts.models import ShiftPreference
        from portal.shifts.schedule import neighbor, parse_month

        this_month = parse_month(None)
        next_month = neighbor(this_month, 1)
        first_monday = next(this_month.replace(day=day) for day in range(1, 8) if this_month.replace(day=day).weekday() == 0)
        self._shift(self.sj, first_monday)
        self.client.force_login(self.sj)
        url = reverse("shifts:mine") + f"?month={next_month:%Y-%m}"
        page = self.client.get(url)
        self.assertContains(page, "と同じ曜日・勤務枠にチェックを入れる")
        before = ShiftPreference.objects.count()
        copied = self.client.get(url + "&copy=previous")
        self.assertContains(copied, "data-prefilled")
        self.assertContains(copied, "まだ保存されていません")
        mondays = sum(1 for week in copied.context["weeks"] for day, _ in week["dates"] if day and day.weekday() == 0)
        checked = {cell["key"] for week in copied.context["weeks"] for row in week["rows"] for cell in row["cells"] if cell["checked"]}
        self.assertEqual(len(checked), mondays)
        self.assertEqual(ShiftPreference.objects.count(), before)

    def test_home_shows_counts_as_tiles(self):
        self.client.force_login(self.staff)
        home = self.client.get(reverse("home"))
        self.assertContains(home, 'class="tile-count"')
        self.assertContains(home, "SJの返答待ち（0 件）")

    # ---- 1.9 ----
    def test_notification_check_does_not_extend_login(self):
        self.client.force_login(self.sj)
        count = self.client.get(reverse("announcements:notification_count"))
        self.assertEqual(count.json()["signed_in"], True)
        self.assertNotIn("sessionid", count.cookies)  # 期限を延ばさない
        alive = self.client.post(reverse("announcements:keep_alive"))
        self.assertEqual(alive.json(), {"ok": True})
        self.assertIn("sessionid", alive.cookies)  # 「ログインを続ける」は延ばす
        self.client.logout()
        self.assertEqual(self.client.get(reverse("announcements:notification_count")).json()["signed_in"], False)

    def test_staff_sets_period_times_and_report_form_uses_them(self):
        from portal.shifts.models import ShiftPeriod

        periods = list(ShiftPeriod.objects.filter(active=True))
        self.client.force_login(self.sj)
        self.assertEqual(self.client.get(reverse("shifts:periods")).status_code, 403)
        self.client.force_login(self.staff)
        data = {}
        for index, period in enumerate(periods):
            data[f"start-{period.pk}"] = f"{9 + index * 2:02}:00"
            data[f"end-{period.pk}"] = f"{10 + index * 2:02}:30"
        bad = dict(data, **{f"end-{periods[0].pk}": "08:00"})
        self.assertContains(self.client.post(reverse("shifts:periods"), bad), "終了は開始より後にしてください", status_code=400)
        self.client.post(reverse("shifts:periods"), data)
        periods[0].refresh_from_db()
        self.assertEqual(periods[0].default_start.strftime("%H:%M"), "09:00")
        day = timezone.localdate()
        self._shift(self.sj, day)
        self.client.force_login(self.sj)
        form = self.client.get(reverse("reports:create"))
        self.assertContains(form, 'id="shift-times"')
        self.assertContains(form, f'"{day.isoformat()}": {{"start": "09:00", "end": "10:30"')

    def test_usual_lines_come_from_own_reports(self):
        from portal.reports.helpers import usual_lines

        for days in (1, 2, 3):
            self._report(self.sj, "\n".join(["・求人票の整理", "・窓口対応", "・その日だけの作業" + str(days)]), days_ago=days)
        self.assertEqual(set(usual_lines(self.sj)), {"求人票の整理", "窓口対応"})
        self.client.force_login(self.sj)
        self.assertContains(self.client.get(reverse("reports:create")), 'data-insert="求人票の整理"')

    @override_settings(PORTAL_SHIFT_DEADLINE_DAY=31)
    def test_shift_deadline_notice_is_sent_once(self):
        from portal.collaboration.models import Notification
        from portal.shifts.home import deadline_for
        from portal.shifts.schedule import neighbor, parse_month

        target = neighbor(parse_month(None), 1)
        with patch("django.utils.timezone.localdate", return_value=deadline_for(target) - timedelta(days=1)):
            self.client.force_login(self.sj)
            self.client.get(reverse("home"))
            self.client.get(reverse("announcements:notification_count"))
            notices = Notification.objects.filter(recipient=self.sj, kind=Notification.Kind.SHIFT_DEADLINE)
            self.assertEqual(notices.count(), 1)
            page = self.client.get(reverse("announcements:notifications"))
            self.assertContains(page, f"?month={target:%Y-%m}")
            self.assertContains(page, "勤務希望の締切が近づいています")

    def test_staff_can_enter_preferences_for_a_member(self):
        from portal.collaboration.models import Notification
        from portal.shifts.schedule import saved_selection

        with _weekday_today() as today:
            month = today.replace(day=1)
            self.client.force_login(self.staff)
            url = reverse("shifts:mine") + f"?month={month:%Y-%m}&member={self.sj.pk}"
            page = self.client.get(url)
            self.assertContains(page, "SJ Aさん</strong>の勤務希望を、職員が代わりに入力しています")
            slot = next(cell["key"] for week in page.context["weeks"] for row in week["rows"] for cell in row["cells"] if cell["day"])
            saved = self.client.post(url, {"version": page.context["form"]["version"].value(), "slots": [slot]})
            self.assertEqual(saved.status_code, 302)
            self.assertIn(f"member={self.sj.pk}", saved["Location"])
            self.assertIn(slot, saved_selection(self.sj, month).picks)
            self.assertTrue(Notification.objects.filter(recipient=self.sj, kind=Notification.Kind.SHIFT_CHANGED).exists())
            self.client.force_login(self.busy)
            self.assertEqual(self.client.get(url).status_code, 200)  # SJ は ?member= を無視して自分の画面
            self.assertNotContains(self.client.get(url), "代わりに入力しています")

    def test_report_excel_has_days_sheet(self):
        import io
        import zipfile

        self._report(self.sj, "受付", days_ago=1)
        self._report(self.sj, "片付け", days_ago=2)
        self.client.force_login(self.staff)
        with zipfile.ZipFile(io.BytesIO(self.client.get(reverse("reports:export")).content)) as book:
            self.assertIn('name="出勤日数"', book.read("xl/workbook.xml").decode())
            days = book.read("xl/worksheets/sheet2.xml").decode()
        self.assertIn(">SJ A<", days)
        self.assertIn("<v>2</v>", days)

    def test_report_excel_keeps_same_name_accounts_separate(self):
        import io
        import zipfile
        from xml.etree import ElementTree

        self.busy.display_name = self.sj.display_name
        self.busy.save(update_fields=["display_name"])
        self._report(self.sj, "受付")
        report = self._report(self.busy, "片付け")
        report.reference_ended_at = report.reference_started_at + timedelta(hours=2)
        report.save(update_fields=["reference_ended_at"])
        self.client.force_login(self.staff)
        export = self.client.get(reverse("reports:export"))
        with zipfile.ZipFile(io.BytesIO(export.content)) as book:
            sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet2.xml"))
        rows = [
            ["".join(cell.itertext()) for cell in row][:3]
            for row in sheet.findall(".//{*}sheetData/{*}row")[3:]
        ]
        self.assertCountEqual(rows, [
            [f"{self.sj.display_name}（{self.sj.login_id}）", "1", "1時間00分"],
            [f"{self.busy.display_name}（{self.busy.login_id}）", "1", "2時間00分"],
        ])
        report_list = reverse("reports:list")
        self.assertContains(self.client.get(report_list), f"{self.busy.display_name}（{self.busy.login_id}）")
        self.client.force_login(self.sj)
        self.assertNotContains(self.client.get(report_list), f"{self.busy.display_name}（{self.busy.login_id}）")

    def test_empty_states_offer_next_step(self):
        self.client.force_login(self.sj)
        self.assertContains(self.client.get(reverse("reports:list")), "日報はまだありません")
        self.assertContains(self.client.get(reverse("announcements:notifications")), "新しい通知はありません")

