from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.accounts.models import RoleGrant
from portal.collaboration.models import AuditEvent

from .models import ShiftMonthResponse, ShiftPeriod, ShiftPreference
from .schedule import saved_selection


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ShiftTests(TestCase):
    month = date(2026, 6, 1)
    selection = ("2026-06-01:1", "2026-06-03:4")

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        users = []
        for name, label, role in (
            ("member", "メンバーA", RoleGrant.Role.SJ),
            ("other", "メンバーB", RoleGrant.Role.SJ),
            ("staff", "職員", RoleGrant.Role.STAFF),
        ):
            user = user_model.objects.create_user(
                f"{name}@example.com", "Test-Only-x82pA",
                display_name=label, must_change_password=False,
            )
            RoleGrant.objects.create(user=user, role=role, granted_by=user)
            users.append(user)
        cls.member, cls.other, cls.staff = users

    def setUp(self):
        self.edit_url = reverse("shifts:mine") + "?month=2026-06"
        self.month_url = reverse("shifts:month") + "?month=2026-06"

    def save(self, user, slots=(), no_preference=False, token=None, **extra):
        self.client.force_login(user)
        return self.client.post(self.edit_url, {
            "version": token or saved_selection(user, self.month).token,
            "slots": list(slots),
            "no_preference": no_preference,
            **extra,
        })

    def test_seeded_grid_and_month_navigation(self):
        self.client.force_login(self.staff)
        self.assertEqual(list(ShiftPeriod.objects.values_list("label", flat=True)), ["1限", "2限", "3限", "4限"])
        month = self.client.get(reverse("shifts:month") + "?month=2026-08")
        self.assertContains(month, "8/3（月）")
        self.assertContains(month, "8/31（月）")
        self.assertNotContains(month, "8/1（土）")
        self.assertContains(month, 'href="?month=2026-07"')
        self.assertContains(month, 'href="?month=2026-09"')
        self.assertEqual(self.client.get(reverse("shifts:month") + "?month=2026-13").status_code, 404)

    def test_save_multiple_preferences_and_staff_can_read(self):
        self.assertRedirects(self.save(self.member, self.selection), self.edit_url)
        self.assertEqual(saved_selection(self.member, self.month).picks, set(self.selection))
        self.assertEqual(saved_selection(self.member, self.month).status, "入力済み")
        event = AuditEvent.objects.get(action="shift.preferences_saved")
        self.assertEqual(event.actor, self.member)
        self.assertEqual(event.metadata["slot_count"], 2)
        self.client.force_login(self.staff)
        # PC用の表とスマートフォン用の表の両方に出る（2枠 × 2）＋職員の「代わりに入力」の選択肢
        self.assertContains(self.client.get(self.month_url), self.member.display_name, count=5)

    def test_members_can_share_slots_and_cancel_only_their_own_picks(self):
        first = self.selection[:1]
        self.save(self.other, first)
        self.save(self.member, first, user_id=self.other.pk)
        self.assertEqual(ShiftPreference.objects.count(), 2)
        self.assertContains(self.client.get(self.month_url), self.member.display_name)
        self.assertContains(self.client.get(self.month_url), self.other.display_name)

        record = ShiftPreference.objects.get(user=self.member)
        self.save(self.member)
        self.assertEqual(saved_selection(self.other, self.month).picks, set(first))
        record.refresh_from_db()
        self.assertIsNotNone(record.canceled_at)
        self.save(self.member, first)
        record.refresh_from_db()
        self.assertIsNone(record.canceled_at)
        self.assertEqual(ShiftPreference.objects.count(), 2)

    def test_no_preference_and_unentered_status_are_distinct(self):
        self.assertEqual(saved_selection(self.member, self.month).status, "未入力")
        self.assertRedirects(self.save(self.member, no_preference=True), self.edit_url)
        self.assertEqual(saved_selection(self.member, self.month).status, "勤務希望なし")
        self.assertTrue(ShiftMonthResponse.objects.filter(user=self.member).exists())
        self.assertRedirects(self.save(self.member, self.selection), self.edit_url)
        self.assertEqual(saved_selection(self.member, self.month).status, "入力済み")
        self.assertFalse(ShiftMonthResponse.objects.filter(user=self.member).exists())

    def test_invalid_slots_and_contradictory_inputs_are_rejected(self):
        for value in ("2026-06-06:1", "2026-05-29:1", "2026-06-01:5"):
            with self.subTest(value=value):
                self.assertContains(self.save(self.member, [value]), "選択できない勤務枠")
        self.assertContains(
            self.save(self.member, self.selection, no_preference=True), "枠のチェックを外してください"
        )
        self.assertFalse(ShiftPreference.objects.exists())

    def test_older_form_does_not_replace_new_selection(self):
        empty_token = saved_selection(self.member, self.month).token
        self.save(self.member, self.selection)
        self.assertEqual(self.save(self.member, self.selection, token=empty_token).status_code, 302)
        self.assertEqual(AuditEvent.objects.filter(action="shift.preferences_saved").count(), 1)
        conflict = self.save(self.member, ["2026-06-02:2"], token=empty_token)
        self.assertContains(conflict, "別の画面で更新されています", status_code=409)
        self.assertEqual(saved_selection(self.member, self.month).picks, set(self.selection))

    def test_staff_cannot_edit_and_login_is_required_for_read(self):
        self.assertIn(reverse("accounts:login"), self.client.get(self.month_url).url)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.month_url).status_code, 200)
        self.assertEqual(self.client.get(self.edit_url).status_code, 403)
        self.assertEqual(self.client.post(self.edit_url, {}).status_code, 403)

    def test_future_preferences_are_hidden_for_suspended_members(self):
        self.save(self.member, self.selection)
        self.member.is_active = False
        self.member.save(update_fields=["is_active"])
        self.client.force_login(self.staff)
        with patch("portal.shifts.views.timezone.localdate", return_value=date(2026, 6, 2)):
            response = self.client.get(self.month_url)
        # PC用の表とスマートフォン用の表の両方に出る
        self.assertContains(response, self.member.display_name, count=2)

    def test_home_shows_status_for_current_and_next_month(self):
        self.save(self.member, self.selection)
        with patch("portal.shifts.schedule.timezone.localdate", return_value=date(2026, 6, 12)):
            home = self.client.get(reverse("home"))
        self.assertContains(home, "2026年6月・入力済み")
        self.assertContains(home, "2026年7月・未入力")
