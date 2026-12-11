from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.accounts.models import RoleGrant
from portal.collaboration.models import AuditEvent, Notification

from .models import Announcement, AnnouncementRecipient


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AnnouncementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.staff = users.create_user(email="staff@example.org", display_name="職員A", must_change_password=False)
        cls.other_staff = users.create_user(email="other@example.org", display_name="職員B", must_change_password=False)
        cls.member = users.create_user(login_id="sj101", display_name="SJ A", must_change_password=False)
        cls.other_member = users.create_user(login_id="sj102", display_name="SJ B", must_change_password=False)
        cls.inactive_member = users.create_user(login_id="sj103", display_name="停止済みSJ", is_active=False)
        cls.outside = users.create_user(email="outside@example.org", display_name="権限なし", must_change_password=False)
        for user in (cls.staff, cls.other_staff):
            RoleGrant.objects.create(user=user, role=RoleGrant.Role.STAFF, granted_by=cls.staff)
        for user in (cls.member, cls.other_member, cls.inactive_member):
            RoleGrant.objects.create(user=user, role=RoleGrant.Role.SJ, granted_by=cls.staff)
        cls.draft = Announcement.objects.create(author=cls.staff, title="面接対策会のお知らせ", body="教室を変更します。")

    def address(self, name):
        return reverse(f"announcements:{name}", args=[self.draft.pk])

    def publish(self):
        self.client.force_login(self.staff)
        response = self.client.post(self.address("publish"), {"version": 1})
        self.assertRedirects(response, self.address("detail"), fetch_redirect_response=False)

    def test_draft_access_and_author_ownership(self):
        self.assertEqual(self.client.get(self.address("detail")).status_code, 302)
        self.client.force_login(self.outside)
        self.assertEqual(self.client.get(reverse("announcements:index")).status_code, 403)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.address("detail")).status_code, 404)
        self.assertEqual(self.client.get(reverse("announcements:create")).status_code, 403)
        self.assertEqual(self.client.post(self.address("publish"), {"version": 1}).status_code, 403)
        self.client.force_login(self.other_staff)
        self.assertEqual(self.client.get(self.address("detail")).status_code, 404)
        self.assertEqual(self.client.post(self.address("publish"), {"version": 1}).status_code, 404)
        self.publish()
        self.client.force_login(self.other_staff)
        response = self.client.get(self.address("detail"))
        self.assertContains(response, self.draft.body)
        self.assertNotContains(response, "閲覧状況")
        self.assertEqual(self.client.post(self.address("withdraw")).status_code, 404)

    def test_publish_snapshots_active_sj_and_is_idempotent(self):
        self.publish()
        again = self.client.post(self.address("publish"), {"version": 1})
        self.assertRedirects(again, self.address("detail"), fetch_redirect_response=False)
        expected = {self.member.pk, self.other_member.pk}
        self.assertEqual(set(self.draft.recipients.values_list("user_id", flat=True)), expected)
        self.assertEqual(set(Notification.objects.values_list("recipient_id", flat=True)), expected)
        self.assertEqual(Notification.objects.count(), 2)
        self.assertEqual(AuditEvent.objects.filter(action="announcement.published").count(), 1)
        self.assertContains(self.client.get(self.address("detail")), "0 人が既読（配信 2 人）")

        new_member = get_user_model().objects.create_user(login_id="sj104", display_name="新規SJ", must_change_password=False)
        RoleGrant.objects.create(user=new_member, role=RoleGrant.Role.SJ, granted_by=self.staff)
        self.client.force_login(new_member)
        self.assertEqual(self.client.get(self.address("detail")).status_code, 404)
        self.assertNotContains(self.client.get(reverse("announcements:index")), self.draft.title)

    def test_opening_body_marks_receipt_and_own_notification(self):
        self.publish()
        self.client.force_login(self.member)
        self.assertContains(self.client.get(reverse("home")), "お知らせ（未読 1 件）")
        inbox = reverse("announcements:notifications")
        response = self.client.get(inbox)
        self.assertContains(response, self.draft.title)
        self.assertNotContains(response, self.draft.body)
        self.assertIsNone(self.draft.recipients.get(user=self.member).read_at)

        other_notification = Notification.objects.get(recipient=self.other_member)
        other_url = reverse("announcements:mark_notification_read", args=[other_notification.pk])
        self.assertEqual(self.client.post(other_url).status_code, 404)

        self.assertContains(self.client.get(self.address("detail")), self.draft.body)
        own_receipt = self.draft.recipients.get(user=self.member)
        self.assertIsNotNone(own_receipt.read_at)
        self.assertIsNotNone(Notification.objects.get(recipient=self.member).read_at)
        self.assertIsNone(self.draft.recipients.get(user=self.other_member).read_at)
        self.assertNotContains(self.client.get(reverse("home")), "お知らせ（未読 1 件）")
        self.client.get(self.address("detail"))
        own_receipt.refresh_from_db()
        self.assertEqual(own_receipt.read_at, Notification.objects.get(recipient=self.member).read_at)
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(self.address("detail")), "1 人が既読（配信 2 人）")

    def test_notification_only_read_and_withdrawal_preserve_original_receipts(self):
        self.publish()
        self.client.force_login(self.member)
        notification = Notification.objects.get(recipient=self.member)
        url = reverse("announcements:mark_notification_read", args=[notification.pk])
        self.assertRedirects(self.client.post(url), reverse("announcements:notifications"))
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)
        self.assertIsNone(self.draft.recipients.get(user=self.member).read_at)
        self.assertContains(self.client.get(reverse("home")), "お知らせ（未読 1 件）")
        self.assertNotContains(self.client.get(reverse("home")), "通知一覧（未読 1 件）")

        self.client.force_login(self.staff)
        self.assertRedirects(self.client.post(self.address("withdraw")), self.address("detail"))
        self.assertContains(self.client.get(self.address("detail")), "0 人が既読（配信 2 人）")
        self.assertEqual(self.client.post(self.address("publish"), {"version": 1}).status_code, 409)

        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.address("detail")).status_code, 404)
        self.assertNotContains(self.client.get(reverse("announcements:notifications")), self.draft.title)
        self.assertEqual(self.client.post(url).status_code, 404)

    def test_edit_conflict_and_draft_create_retry(self):
        self.client.force_login(self.staff)
        data = {"title": "更新後のお知らせ", "body": "更新後の本文", "version": 1}
        self.assertRedirects(self.client.post(self.address("edit"), data), self.address("detail"))
        self.assertEqual(self.client.post(self.address("edit"), data).status_code, 409)
        self.assertEqual(self.client.post(self.address("publish"), {"version": 1}).status_code, 409)
        self.assertEqual(Notification.objects.count(), 0)
        create = reverse("announcements:create")
        data["submission_key"] = uuid4()
        self.assertEqual(self.client.post(create, data).url, self.client.post(create, data).url)
        self.assertEqual(Announcement.objects.count(), 2)

    def test_publish_rolls_back_if_notification_creation_fails(self):
        self.client.force_login(self.staff)
        with patch.object(Notification.objects, "bulk_create", side_effect=RuntimeError("test failure")):
            with self.assertRaisesMessage(RuntimeError, "test failure"):
                self.client.post(self.address("publish"), {"version": 1})
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.state, Announcement.State.DRAFT)
        self.assertEqual(self.draft.version, 1)
        self.assertFalse(AnnouncementRecipient.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def create_individual(self, recipient):
        # 新規作成は個別メッセージに一本化した。以前に作られた個別のお知らせ（下書き）を再現する
        self.client.force_login(self.staff)
        return Announcement.objects.create(
            author=self.staff, target_recipient=recipient, title="個別連絡のテスト", body="個別本文です。",
        )

    def test_individual_creation_is_replaced_by_direct_messages(self):
        create = reverse("announcements:create_individual")
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(create).status_code, 403)
        self.client.force_login(self.staff)
        self.assertNotContains(self.client.get(reverse("home")), create)
        self.assertNotContains(self.client.get(reverse("announcements:index")), create)
        self.assertRedirects(self.client.get(create), reverse("messaging:start"))
        response = self.client.post(create, {"title": "個別連絡", "body": "本文", "submission_key": uuid4(), "target_recipient": self.member.pk})
        self.assertRedirects(response, reverse("messaging:start"))
        self.assertEqual(Announcement.objects.count(), 1)

    def test_individual_notice_appears_only_in_recipients_notifications(self):
        notice = self.create_individual(self.member)
        detail = reverse("announcements:detail", args=[notice.pk])
        publish = reverse("announcements:publish", args=[notice.pk])
        self.assertContains(self.client.get(detail), "この宛先に送る")
        self.assertNotContains(self.client.get(detail), "SJ全員に配信する")
        for _attempt in range(2):
            self.assertRedirects(self.client.post(publish, {"version": 1}), detail, fetch_redirect_response=False)
        self.assertEqual(list(notice.recipients.values_list("user_id", flat=True)), [self.member.pk])
        self.assertEqual(list(Notification.objects.values_list("recipient_id", flat=True)), [self.member.pk])

        for user in (self.other_member, self.other_staff):
            self.client.force_login(user)
            self.assertEqual(self.client.get(detail).status_code, 404)
            self.assertNotContains(self.client.get(reverse("announcements:index")), notice.title)
        self.client.force_login(self.other_member)
        self.assertNotContains(self.client.get(reverse("announcements:notifications")), notice.title)

        self.client.force_login(self.member)
        self.assertContains(self.client.get(reverse("announcements:index")), notice.title)
        self.assertContains(self.client.get(reverse("announcements:notifications")), notice.title)
        self.assertContains(self.client.get(reverse("home")), "通知一覧（未読 1 件）")
        self.assertContains(self.client.get(reverse("home")), "お知らせ（未読 1 件）")
        self.assertContains(self.client.get(detail), notice.body)
        self.assertIsNotNone(notice.recipients.get().read_at)
        self.assertIsNotNone(Notification.objects.get().read_at)

        self.client.force_login(self.staff)
        self.assertContains(self.client.get(detail), "1 人が既読（配信 1 人）")
        withdraw = reverse("announcements:withdraw", args=[notice.pk])
        self.assertRedirects(self.client.post(withdraw), detail)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(detail).status_code, 404)
        self.assertNotContains(self.client.get(reverse("announcements:notifications")), notice.title)

    def test_stopped_individual_recipient_cannot_be_sent_and_draft_can_be_readdressed(self):
        notice = self.create_individual(self.member)
        detail = reverse("announcements:detail", args=[notice.pk])
        publish = reverse("announcements:publish", args=[notice.pk])
        get_user_model().objects.filter(pk=self.member.pk).update(is_active=False)
        response = self.client.post(publish, {"version": 1})
        self.assertContains(response, "この宛先には送信できません。", status_code=409)
        notice.refresh_from_db()
        self.assertEqual(notice.state, Announcement.State.DRAFT)
        self.assertFalse(Notification.objects.exists())

        edit = reverse("announcements:edit", args=[notice.pk])
        self.assertRedirects(self.client.post(edit, {
            "version": 1, "target_recipient": self.other_member.pk, "title": notice.title, "body": notice.body,
        }), detail)
        self.assertRedirects(self.client.post(publish, {"version": 2}), detail)
        self.assertEqual(Notification.objects.get().recipient_id, self.other_member.pk)

    def test_search_announcements_by_words(self):
        self.publish()
        Announcement.objects.create(author=self.staff, title="年末の閉室", body="窓口を閉めます。")
        self.client.force_login(self.staff)
        found = self.client.get(reverse("announcements:index"), {"q": "面接 教室"})
        self.assertContains(found, "面接対策会のお知らせ")
        self.assertNotContains(found, "年末の閉室")
        self.assertContains(found, "条件に合うお知らせ：1 件")
        self.client.force_login(self.member)
        self.assertContains(self.client.get(reverse("announcements:index"), {"q": "面接"}), "面接対策会のお知らせ")
        self.assertContains(self.client.get(reverse("announcements:index"), {"q": "存在しない"}), "条件に合うお知らせはありません")

    def test_notification_count_for_live_badge(self):
        self.publish()
        self.client.force_login(self.member)
        data = self.client.get(reverse("announcements:notification_count")).json()
        self.assertEqual((data["unread"], data["signed_in"]), (1, True))
        # 開いたままの画面でも「新しいお知らせ」を知らせられるよう、いちばん新しい未読を返す
        self.assertEqual(data["latest_announcement"]["title"], "面接対策会のお知らせ")
        delivered = self.draft.recipients.get(user=self.member).delivered_at
        self.assertEqual(data["latest_announcement"]["delivered_at"], delivered.isoformat(timespec="microseconds"))
        self.assertContains(self.client.get(reverse("home")), "新しいお知らせ")
        self.client.get(self.address("detail"))
        self.assertIsNone(self.client.get(reverse("announcements:notification_count")).json()["latest_announcement"])
        self.assertNotContains(self.client.get(reverse("home")), 'class="news-banner"')
        self.client.force_login(self.outside)
        data = self.client.get(reverse("announcements:notification_count")).json()
        self.assertEqual((data["unread"], data["signed_in"], data["latest_announcement"]), (0, True, None))

    def test_author_can_remind_only_unread_members_once_a_day(self):
        self.publish()
        self.client.force_login(self.member)
        self.client.get(self.address("detail"))  # SJ A は読んだ
        self.client.force_login(self.staff)
        detail = self.client.get(self.address("detail"))
        self.assertContains(detail, "もう一度知らせる")
        self.client.post(reverse("announcements:remind", args=[self.draft.pk]))
        self.client.post(reverse("announcements:remind", args=[self.draft.pk]))
        reminders = Notification.objects.filter(dedupe_key__contains=":remind:")
        self.assertEqual(set(reminders.values_list("recipient_id", flat=True)), {self.other_member.pk})
        self.client.force_login(self.other_staff)
        self.assertEqual(self.client.post(reverse("announcements:remind", args=[self.draft.pk])).status_code, 404)

