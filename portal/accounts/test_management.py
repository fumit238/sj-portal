from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from portal.collaboration.models import AuditEvent

from .models import RoleGrant


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.password = "Local-test-8Yv62"
        cls.next_password = "New-test-5Pj72"
        cls.staff = User.objects.create_user(
            "staff@example.com", cls.password, display_name="Staff", must_change_password=False
        )
        cls.other_staff = User.objects.create_user(
            "other-staff@example.com", cls.password, display_name="Other staff", must_change_password=False
        )
        cls.reader = User.objects.create_user(
            "reader@example.com", cls.password, display_name="Reader", must_change_password=False
        )
        cls.member = User.objects.create_user(
            login_id="member001", password=cls.password,
            display_name="Member", must_change_password=False
        )
        for actor, role in (
            (cls.staff, RoleGrant.Role.STAFF),
            (cls.other_staff, RoleGrant.Role.STAFF),
            (cls.member, RoleGrant.Role.SJ),
        ):
            RoleGrant.objects.create(user=actor, role=role, granted_by=cls.staff)

    def test_roles_required_for_management_and_direct_posts(self):
        for user in [self.member, self.reader]:
            with self.subTest(user=str(user)):
                self.client.force_login(user)
                self.assertEqual(self.client.get(reverse("accounts:member_list")).status_code, 403)
                address = reverse("accounts:member_suspend", args=[self.member.pk])
                self.assertEqual(self.client.post(address).status_code, 403)
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_active)

    def test_staff_role_alone_can_open_account_management(self):
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("home")), "アカウント管理")
        self.assertEqual(self.client.get(reverse("accounts:member_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("accounts:member_create")).status_code, 200)

    def test_member_creation_validates_and_records_only_an_event(self):
        self.client.force_login(self.staff)
        address = reverse("accounts:member_create")
        payload = {
            "login_id": "NM001", "display_name": "New", "password1": self.next_password,
            "password2": "different",
        }
        self.assertContains(self.client.post(address, payload), "パスワードが一致しません")
        payload["password2"] = self.next_password
        self.assertRedirects(self.client.post(address, payload), reverse("accounts:member_list"))

        member = get_user_model().objects.get(login_id="nm001")
        self.assertIsNone(member.email)
        self.assertTrue(member.must_change_password)
        self.assertTrue(member.check_password(self.next_password))
        self.assertTrue(member.role_grants.filter(role=RoleGrant.Role.SJ).exists())
        event = AuditEvent.objects.get(subject_user=member)
        self.assertEqual(event.action, "account.member_created")
        self.assertEqual(event.metadata, {})
        self.assertNotContains(self.client.get(reverse("accounts:member_list")), self.next_password)

        self.assertContains(self.client.post(address, payload), "このログインIDは登録済み")
        self.assertEqual(AuditEvent.objects.filter(subject_user=member).count(), 1)

    def test_reissue_ends_old_session_and_requires_change_on_new_login(self):
        member_client = Client()
        member_client.force_login(self.member)
        self.assertEqual(member_client.get(reverse("home")).status_code, 200)

        self.client.force_login(self.staff)
        address = reverse("accounts:member_reissue", args=[self.member.pk])
        self.assertRedirects(self.client.post(address, {
            "password1": self.next_password, "password2": self.next_password,
        }), reverse("accounts:member_list"))

        self.assertIn(reverse("accounts:login"), member_client.get(reverse("home")).url)
        self.assertFalse(member_client.login(username=self.member.login_id, password=self.password))
        self.assertTrue(member_client.login(username=self.member.login_id, password=self.next_password))
        self.assertRedirects(
            member_client.get(reverse("home")), reverse("accounts:password_change")
        )
        self.member.refresh_from_db()
        self.assertEqual(self.member.session_version, 1)

    def test_suspend_invalidates_session_even_after_reactivation_and_logs_once(self):
        member_client = Client()
        member_client.force_login(self.member)
        self.client.force_login(self.staff)
        address = reverse("accounts:member_suspend", args=[self.member.pk])
        self.assertContains(self.client.get(address), "ログインできなくなります")
        self.assertContains(self.client.post(address), "ログインできなくなります")
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_active)
        for _attempt in range(2):
            self.assertRedirects(self.client.post(address, {"confirm": "stop"}), reverse("accounts:member_list"))
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_active)
        self.assertEqual(self.member.session_version, 1)
        self.assertEqual(AuditEvent.objects.filter(action="account.member_suspended").count(), 1)
        self.assertFalse(Client().login(username=self.member.login_id, password=self.password))

        get_user_model().objects.filter(pk=self.member.pk).update(is_active=True)
        self.assertRedirects(member_client.get(reverse("home")), reverse("accounts:login"))

    def test_staff_cannot_target_other_staff_accounts(self):
        RoleGrant.objects.create(
            user=self.other_staff, role=RoleGrant.Role.SJ, granted_by=self.staff
        )
        self.client.force_login(self.staff)
        for route in ("accounts:member_suspend", "accounts:member_reissue"):
            address = reverse(route, args=[self.other_staff.pk])
            self.assertEqual(self.client.post(address).status_code, 404)
        # 職員アカウントは「職員アカウント」の一覧に出て、SJの一覧には出ない
        listing = self.client.get(reverse("accounts:member_list"))
        self.assertNotIn(self.other_staff, list(listing.context["members"]))
        self.assertIn(self.other_staff, list(listing.context["staff_accounts"]))

    # ---- 職員アカウントの管理 ----
    def test_staff_can_add_staff_who_signs_in_with_email_and_gets_staff_role(self):
        self.client.force_login(self.staff)
        address = reverse("accounts:staff_create")
        payload = {"display_name": "新任職員", "email": "New.Staff@Example.com",
                   "password1": self.next_password, "password2": self.next_password}
        self.assertRedirects(self.client.post(address, payload), reverse("accounts:member_list"))
        created = get_user_model().objects.get(email="new.staff@example.com")
        self.assertIsNone(created.login_id)
        self.assertTrue(created.must_change_password)
        self.assertEqual(set(created.role_grants.values_list("role", flat=True)), {RoleGrant.Role.STAFF})
        self.assertEqual(AuditEvent.objects.get(subject_user=created).action, "account.staff_created")
        self.assertContains(self.client.post(address, payload), "このメールアドレスは登録済みです。")
        client = Client()
        self.assertTrue(client.login(username="new.staff@example.com", password=self.next_password))
        self.assertRedirects(client.get(reverse("home")), reverse("accounts:password_change"))

    def test_sj_cannot_use_any_staff_account_screens(self):
        self.client.force_login(self.member)
        for route, args in (
            ("accounts:staff_create", []),
            ("accounts:staff_reissue", [self.other_staff.pk]),
            ("accounts:staff_suspend", [self.other_staff.pk]),
            ("accounts:account_edit", ["staff", self.other_staff.pk]),
        ):
            self.assertEqual(self.client.get(reverse(route, args=args)).status_code, 403)
        self.assertEqual(self.client.post(reverse("accounts:account_reactivate", args=["member", self.member.pk])).status_code, 403)

    def test_edit_display_name_and_login_identifier(self):
        self.client.force_login(self.staff)
        member_edit = reverse("accounts:account_edit", args=["member", self.member.pk])
        self.assertRedirects(self.client.post(member_edit, {"display_name": "改名SJ", "login_id": "SJ900"}),
                             reverse("accounts:member_list"))
        self.member.refresh_from_db()
        self.assertEqual((self.member.display_name, self.member.login_id), ("改名SJ", "sj900"))
        staff_edit = reverse("accounts:account_edit", args=["staff", self.other_staff.pk])
        self.assertContains(self.client.post(staff_edit, {"display_name": "x", "email": self.staff.email}),
                            "このメールアドレスは登録済みです。")
        self.assertRedirects(self.client.post(staff_edit, {"display_name": "異動後", "email": "moved@example.com"}),
                             reverse("accounts:member_list"))
        self.other_staff.refresh_from_db()
        self.assertEqual(self.other_staff.email, "moved@example.com")
        # SJ を職員の画面で、職員を SJ の画面で変更することはできない
        self.assertEqual(self.client.get(reverse("accounts:account_edit", args=["staff", self.member.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("accounts:account_edit", args=["admin", self.member.pk])).status_code, 404)

    def test_staff_suspension_protects_self_and_last_staff_and_can_be_reactivated(self):
        self.client.force_login(self.staff)
        own = reverse("accounts:staff_suspend", args=[self.staff.pk])
        self.assertRedirects(self.client.post(own, {"confirm": "stop"}), reverse("accounts:member_list"))
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.is_active)
        self.assertEqual(self.client.get(reverse("accounts:staff_reissue", args=[self.staff.pk])).status_code, 404)

        other = reverse("accounts:staff_suspend", args=[self.other_staff.pk])
        self.assertRedirects(self.client.post(other, {"confirm": "stop"}), reverse("accounts:member_list"))
        self.other_staff.refresh_from_db()
        self.assertFalse(self.other_staff.is_active)
        self.assertFalse(Client().login(username=self.other_staff.email, password=self.password))

        reactivate = reverse("accounts:account_reactivate", args=["staff", self.other_staff.pk])
        self.assertRedirects(self.client.post(reactivate), reverse("accounts:member_list"))
        self.other_staff.refresh_from_db()
        self.assertTrue(self.other_staff.is_active)
        self.assertTrue(Client().login(username=self.other_staff.email, password=self.password))
        self.assertEqual(AuditEvent.objects.filter(action="account.member_reactivated").count(), 1)
        # 自分を止められないため、画面からの操作で職員が0人になることはない（コード側にも念のため確認を入れている）
        self.assertTrue(get_user_model().objects.filter(role_grants__role=RoleGrant.Role.STAFF, is_active=True).exists())

    def test_staff_reissue_for_another_staff_member(self):
        self.client.force_login(self.staff)
        address = reverse("accounts:staff_reissue", args=[self.other_staff.pk])
        self.assertRedirects(self.client.post(address, {"password1": self.next_password, "password2": self.next_password}),
                             reverse("accounts:member_list"))
        self.other_staff.refresh_from_db()
        self.assertTrue(self.other_staff.must_change_password)
        self.assertTrue(self.other_staff.check_password(self.next_password))

    def test_account_management_post_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.staff)
        self.assertEqual(client.post(reverse("accounts:member_create")).status_code, 403)

    def test_bootstrap_grants_portal_permissions_only(self):
        out = StringIO()
        with patch(
            "portal.accounts.management.commands.bootstrap_staff.getpass",
            side_effect=[self.next_password, self.next_password],
        ):
            call_command(
                "bootstrap_staff", email="setup@example.com", name="Setup", stdout=out
            )
        self.assertIn("職員アカウントを作りました", out.getvalue())
        user = get_user_model().objects.get(email="setup@example.com")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(
            set(user.role_grants.values_list("role", flat=True)),
            {RoleGrant.Role.STAFF},
        )

    # ---- 最初の職員アカウント：入力の誤りを日本語で伝え、画面からならその場で聞き直す ----
    def _bootstrap(self, *, passwords, inputs=(), interactive=False, **options):
        out = StringIO()
        with patch("portal.accounts.management.commands.bootstrap_staff.getpass", side_effect=list(passwords)), \
             patch("builtins.input", side_effect=list(inputs)), \
             patch("portal.accounts.management.commands.bootstrap_staff.Command._interactive", return_value=interactive):
            call_command("bootstrap_staff", stdout=out, **options)
        return out.getvalue()

    def test_bootstrap_rejects_bad_input_in_japanese_when_not_interactive(self):
        from django.core.management.base import CommandError

        cases = [
            ({"email": "not-an-email", "name": "A"}, [self.next_password] * 2, "メールアドレスの形になっていません"),
            ({"email": "ｙａｍａｄａ＠example.com", "name": "A"}, [self.next_password] * 2, "メールアドレスの形になっていません"),
            ({"email": self.staff.email, "name": "A"}, [self.next_password] * 2, "すでに登録されています"),
            ({"email": "x@example.com", "name": "  "}, [self.next_password] * 2, "名前が空欄です"),
            ({"email": "x@example.com", "name": "A"}, [self.next_password, "different-Pass9"], "一致しません"),
            ({"email": "x@example.com", "name": "A"}, ["short", "short"], "パスワードが短すぎます"),
        ]
        for options, passwords, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesMessage(CommandError, message):
                    self._bootstrap(passwords=passwords, **options)
        self.assertFalse(get_user_model().objects.filter(email="x@example.com").exists())

    def test_bootstrap_cancelled_input_ends_with_japanese_message(self):
        from django.core.management.base import CommandError

        with self.assertRaisesMessage(CommandError, "入力が中断されました"):
            self._bootstrap(interactive=True, inputs=[EOFError()], passwords=[])
        with self.assertRaisesMessage(CommandError, "入力が中断されました"):
            self._bootstrap(interactive=True, email="z@example.com", name="Z", passwords=[KeyboardInterrupt()])

    def test_bootstrap_asks_again_on_screen_until_input_is_valid(self):
        output = self._bootstrap(
            interactive=True,
            inputs=["yamada@", "Yamada@Example.ac.jp", "", "就職課 山田"],
            passwords=["abc", "abc", self.next_password, "typo-Pass77", self.next_password, self.next_password],
        )
        self.assertIn("メールアドレスの形になっていません", output)
        self.assertIn("名前が空欄です", output)
        self.assertIn("パスワードが短すぎます", output)
        self.assertIn("一致しません", output)
        user = get_user_model().objects.get(email="yamada@example.ac.jp")
        self.assertEqual(user.display_name, "就職課 山田")
        self.assertTrue(user.check_password(self.next_password))
