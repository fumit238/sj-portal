from asgiref.sync import async_to_sync
from django.contrib.auth import aauthenticate, get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import RoleGrant


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class LoginIdentifierTests(TestCase):
    password = "SJ-Local-test-48j"

    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.member = users.create_user(login_id="SJ108", display_name="SJ test", password=cls.password)
        cls.migrated = users.create_user(
            login_id="legacy-sj", email="old-address@example.com", display_name="Legacy",
            password=cls.password, must_change_password=False,
        )
        cls.staff = users.create_user(
            login_id="staff-old-id", email="staff@example.com", display_name="Staff",
            password=cls.password, must_change_password=False,
        )
        for user, role in ((cls.member, RoleGrant.Role.SJ), (cls.migrated, RoleGrant.Role.SJ), (cls.staff, RoleGrant.Role.STAFF)):
            RoleGrant.objects.create(user=user, role=role, granted_by=cls.staff)

    def test_sj_uses_case_insensitive_id_and_must_change_initial_password(self):
        self.assertIsNone(self.member.email)
        self.assertEqual(self.member.login_id, "sj108")
        response = self.client.post(reverse("accounts:login"), {
            "username": "SJ108", "password": self.password,
        })
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse("home")), reverse("accounts:password_change"))

    def test_legacy_member_uses_the_id_with_the_existing_password(self):
        self.assertFalse(self.client.login(username=self.migrated.email, password=self.password))
        self.assertTrue(self.client.login(username=self.migrated.login_id, password=self.password))
        self.assertEqual(self.client.get(reverse("home")).status_code, 200)

    def test_staff_uses_email_and_can_open_management(self):
        self.assertFalse(self.client.login(username=self.staff.login_id, password=self.password))
        self.assertTrue(self.client.login(username=self.staff.email.upper(), password=self.password))
        self.assertEqual(self.client.get(reverse("accounts:member_list")).status_code, 200)

    def test_async_backend_has_the_same_identity_rules(self):
        self.assertIsNone(async_to_sync(aauthenticate)(username=self.migrated.email, password=self.password))
        self.assertEqual(async_to_sync(aauthenticate)(username=self.migrated.login_id, password=self.password), self.migrated)
