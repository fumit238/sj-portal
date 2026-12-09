from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class LoginTests(TestCase):
    def setUp(self):
        self.initial_password = "Test-only-start-Fx9p6"
        self.user = get_user_model().objects.create_user(
            email="sj-test@example.com",
            display_name="テスト",
            password=self.initial_password,
        )

    def test_first_login_requires_change_and_keeps_session_after_change(self):
        login = self.client.post(reverse("accounts:login"), {
            "username": "SJ-TEST@example.com",
            "password": self.initial_password,
        })
        self.assertRedirects(login, reverse("home"), fetch_redirect_response=False)
        change_url = reverse("accounts:password_change")
        self.assertRedirects(self.client.get(reverse("home")), change_url)
        self.assertRedirects(self.client.get(reverse("admin:index")), change_url)

        new_password = "Test-only-new-Wv7s4"
        changed = self.client.post(change_url, {
            "old_password": self.initial_password,
            "new_password1": new_password,
            "new_password2": new_password,
        })
        self.assertRedirects(changed, reverse("home"))
        self.user.refresh_from_db()
        self.assertFalse(self.user.must_change_password)
        self.assertTrue(self.user.check_password(new_password))

    def test_inactive_user_cannot_sign_in(self):
        self.user.is_active = False
        self.user.save()
        self.assertFalse(self.client.login(
            username=self.user.email, password=self.initial_password,
        ))

    def test_deactivation_blocks_an_existing_session(self):
        self.client.force_login(self.user)
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.client.get(reverse("home")).status_code, 302)
        self.assertTrue(
            self.client.get(reverse("home")).url.startswith(reverse("accounts:login")),
        )
