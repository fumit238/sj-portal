from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

from .models import RoleGrant


class PortalLayoutTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.staff = users.create_user(email="staff@example.org", display_name="職員A", must_change_password=False)
        cls.sj = users.create_user(login_id="sj-test", display_name="SJ A", must_change_password=False)
        cls.pending = users.create_user(login_id="sj-pending", display_name="新規SJ")
        for user, role in ((cls.staff, RoleGrant.Role.STAFF), (cls.sj, RoleGrant.Role.SJ), (cls.pending, RoleGrant.Role.SJ)):
            RoleGrant.objects.create(user=user, role=role, granted_by=cls.staff)

    def test_staff_menu_is_shared_and_tracks_current_section(self):
        self.assertIsNotNone(finders.find("portal/portal.css"))
        self.client.force_login(self.staff)
        response = self.client.get(reverse("schedule:index"))
        self.assertContains(response, "portal/portal.css")
        self.assertContains(response, 'href="/calendar/" aria-current="page"')
        self.assertContains(response, reverse("announcements:notifications"))
        self.assertContains(response, reverse("accounts:member_list"))
        self.assertContains(response, '<summary aria-label="主なメニュー">メニュー</summary>')

    def test_sj_home_actions_and_restricted_account_layout(self):
        self.client.force_login(self.sj)
        response = self.client.get(reverse("home"))
        self.assertContains(response, "日報を書く")
        self.assertContains(response, "勤務希望")
        self.assertNotContains(response, reverse("work_requests:create"))
        self.assertNotContains(response, reverse("accounts:member_list"))
        self.client.force_login(self.pending)
        response = self.client.get(reverse("accounts:password_change"))
        self.assertNotContains(response, 'class="portal-sidebar"')
        self.assertContains(response, "パスワードの変更")

    def test_first_login_logout_is_set_apart_from_change_button(self):
        # 初回は上の帯にログアウトがないので、ページの下に離して控えめに出す（「変更する」と押し間違えない）
        self.client.force_login(self.pending)
        response = self.client.get(reverse("accounts:password_change"))
        self.assertContains(response, 'class="form-aside"')
        self.assertContains(response, '<button type="submit" class="button-quiet">ログアウト</button>', html=True)
        # ふだんのパスワード変更では、上の帯のログアウトだけ
        self.client.force_login(self.sj)
        self.assertNotContains(self.client.get(reverse("accounts:password_change")), 'class="form-aside"')

    def test_install_page_and_manifest_can_be_loaded_without_signing_in(self):
        url = reverse("pwa_manifest")
        login = self.client.get(reverse("accounts:login"))
        self.assertContains(login, f'<link rel="manifest" href="{url}">')
        self.assertContains(login, "アプリをインストール")
        response = self.client.get(url)
        self.assertEqual(response.headers["Content-Type"], "application/manifest+json")
        manifest = response.json()
        self.assertEqual(manifest["start_url"], reverse("home"))
        self.assertEqual(manifest["display"], "standalone")
        for size, icon in zip((192, 512), manifest["icons"], strict=True):
            self.assertEqual(icon["sizes"], f"{size}x{size}")
            self.assertIsNotNone(finders.find(f"portal/app-{size}.png"))

    def test_app_assets_remain_available_during_mandatory_password_change(self):
        self.client.force_login(self.pending)
        self.assertEqual(self.client.get(reverse("pwa_manifest")).status_code, 200)
        worker = self.client.get(reverse("pwa_worker"))
        self.assertContains(worker, "ネットワークに接続してから開き直してください。")
        self.assertNotContains(worker, self.pending.display_name)
        self.assertIn("no-cache", worker.headers["Cache-Control"])
        self.assertRedirects(self.client.get(reverse("home")), reverse("accounts:password_change"))
