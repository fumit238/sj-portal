from datetime import date, datetime
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import RoleGrant
from portal.collaboration.models import AuditEvent
from portal.shifts.models import ShiftPeriod, ShiftPreference, ShiftSlot
from portal.tasks.models import Task

from .calendar_feed import entries_for
from .models import CalendarEvent, Project


def in_tokyo(year, month, day, hour=0, minute=0):
    return timezone.make_aware(datetime(year, month, day, hour, minute))


class CalendarWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.staff = users.create_user(email="staff@example.org", display_name="職員A", must_change_password=False)
        cls.member = users.create_user(login_id="sj01", display_name="SJ A", must_change_password=False)
        cls.outside = users.create_user(email="other@example.org", display_name="権限なし", must_change_password=False)
        RoleGrant.objects.create(user=cls.staff, role=RoleGrant.Role.STAFF, granted_by=cls.staff)
        RoleGrant.objects.create(user=cls.member, role=RoleGrant.Role.SJ, granted_by=cls.staff)

    def data(self, **fields):
        return {
            "title": "面接対策会", "state": CalendarEvent.State.TENTATIVE, "start_date": "2026-11-30",
            "end_date": "2026-12-01", "all_day": "on", **fields,
        }

    def test_event_author_can_update_and_repeated_create_and_stale_edit_are_safe(self):
        create = reverse("schedule:create")
        self.client.force_login(self.member)
        self.assertContains(self.client.get(reverse("home")), reverse("schedule:index"))
        key = uuid4()
        data = self.data(submission_key=key, owner=self.staff.pk)
        detail = reverse("schedule:detail", args=[key])
        edit = reverse("schedule:edit", args=[key])
        for _attempt in range(2):
            self.assertRedirects(self.client.post(create, data), detail)
        event = CalendarEvent.objects.get(pk=key)
        self.assertEqual(event.owner, self.member)
        self.assertEqual(event.start_at, in_tokyo(2026, 11, 30))
        self.assertEqual(event.end_at, in_tokyo(2026, 12, 2))
        self.assertEqual(AuditEvent.objects.filter(action="calendar_event.created").count(), 1)
        self.assertContains(self.client.get(detail), "2026/11/30〜2026/12/01・終日")

        self.client.force_login(self.staff)
        self.assertContains(self.client.get(detail), event.title)
        self.assertEqual(self.client.get(edit).status_code, 403)
        self.assertEqual(self.client.post(edit, self.data(version=1)).status_code, 403)
        self.client.force_login(self.outside)
        self.assertEqual(self.client.get(reverse("schedule:index")).status_code, 403)

        self.client.force_login(self.member)
        edit_form = self.client.get(edit).context["form"]
        self.assertEqual(edit_form.initial["end_date"], date(2026, 12, 1))
        update = self.data(version=1, state=CalendarEvent.State.CONFIRMED)
        self.assertRedirects(self.client.post(edit, update), detail)
        self.assertEqual(self.client.post(edit, update).status_code, 409)
        event.refresh_from_db()
        self.assertEqual(event.state, CalendarEvent.State.CONFIRMED)
        self.assertEqual(event.version, 2)

    def test_timed_event_validation_and_end_at_midnight(self):
        self.client.force_login(self.staff)
        create = reverse("schedule:create")
        key = uuid4()
        data = self.data(submission_key=key, all_day="", end_date="", start_time="22:00", end_time="01:00")
        self.assertContains(self.client.post(create, data), "終了日時は開始日時より後にしてください。")
        self.assertContains(self.client.post(create, {**data, "end_time": ""}), "終了時刻を入力してください。")
        self.assertRedirects(self.client.post(create, {**data, "end_date": "2026-12-01", "end_time": "00:00"}),
                             reverse("schedule:detail", args=[key]))
        first = date(2026, 11, 30)
        second = date(2026, 12, 1)
        entries = entries_for(first, second, first)
        self.assertEqual(entries[first][0].note, "22:00〜24:00")
        self.assertNotIn(second, entries)

    def test_event_form_recovers_from_a_missing_key_and_preserves_valid_retry(self):
        self.client.force_login(self.member)
        create = reverse("schedule:create")
        original_key = self.client.get(create).context["form"]["submission_key"].value()
        invalid = self.client.post(create, self.data(submission_key=original_key, title=""))
        self.assertContains(invalid, "イベント名を入力してください。")
        self.assertEqual(invalid.context["form"]["submission_key"].value(), str(original_key))

        recovered = self.client.post(create, self.data())
        self.assertContains(recovered, "もう一度保存してください。")
        self.assertNotContains(recovered, "隠しフィールド")
        self.assertContains(recovered, 'value="面接対策会"')
        self.assertFalse(CalendarEvent.objects.exists())
        retry_key = recovered.context["form"]["submission_key"].value()
        detail = reverse("schedule:detail", args=[retry_key])
        for _attempt in range(2):
            self.assertRedirects(self.client.post(create, self.data(submission_key=retry_key)), detail)
        self.assertEqual(CalendarEvent.objects.count(), 1)

    def test_sj_cannot_cancel_staff_event_by_opening_or_posting_to_its_url(self):
        event = CalendarEvent.objects.create(
            owner=self.staff, title="就職課イベント", start_at=in_tokyo(2026, 11, 30),
            end_at=in_tokyo(2026, 12, 1), state=CalendarEvent.State.CONFIRMED,
        )
        self.client.force_login(self.member)
        cancel = reverse("schedule:cancel", args=[event.pk])
        self.assertEqual(self.client.get(cancel).status_code, 403)
        self.assertEqual(self.client.post(cancel, {"version": event.version}).status_code, 403)
        event.refresh_from_db()
        self.assertEqual(event.state, CalendarEvent.State.CONFIRMED)

    def test_calendar_combines_public_sources_and_preserves_shift_visibility(self):
        first = date(2026, 11, 30)
        second = date(2026, 12, 1)
        project = Project.objects.create(owner=self.member, name="企画実施日", target_on=second)
        task = Task.objects.create(created_by=self.member, title="資料締切", due_date=second, project=project)
        Task.objects.create(created_by=self.member, title="取消済み業務", due_date=second, status=Task.Status.CANCELED)
        event = CalendarEvent.objects.create(
            owner=self.staff, title="企画のイベント", project=project, start_at=in_tokyo(2026, 11, 30),
            end_at=in_tokyo(2026, 12, 2), all_day=True,
        )
        period = ShiftPeriod.objects.filter(active=True).first()
        if period is None:
            period = ShiftPeriod.objects.create(code=1, label="1限", sort_order=1)
        slot = ShiftSlot.objects.create(shift_date=second, period=period)
        ShiftPreference.objects.create(slot=slot, user=self.member)
        ShiftPreference.objects.create(slot=slot, user=self.outside, canceled_at=in_tokyo(2026, 11, 30))
        self.client.force_login(self.member)
        url = reverse("schedule:index")
        for mode in ("week", "month"):
            response = self.client.get(url, {"view": mode, "date": first})
            self.assertContains(response, reverse("schedule:detail", args=[event.pk]), count=2)
            self.assertContains(response, reverse("planning:detail", args=[project.pk]))
            self.assertContains(response, reverse("tasks:detail", args=[task.pk]))
            self.assertContains(response, f"{reverse('shifts:month')}?month=2026-12")
            self.assertContains(response, "勤務希望")
            self.assertContains(response, "仮予定")
            self.assertNotContains(response, "取消済み業務")
            self.assertNotContains(response, "権限なし")

        get_user_model().objects.filter(pk=self.member.pk).update(is_active=False)
        self.assertFalse(any(row.category == "shift" for row in entries_for(first, second, first)[second]))
        past = date(2026, 12, 2)
        self.assertTrue(any(row.category == "shift" for row in entries_for(first, second, past)[second]))

    def test_event_cancellation_is_confirmed_owner_only_and_keeps_the_record(self):
        event = CalendarEvent.objects.create(
            owner=self.member, title="中止テストの予定", start_at=in_tokyo(2026, 11, 30),
            end_at=in_tokyo(2026, 12, 1), all_day=True, state=CalendarEvent.State.CONFIRMED,
        )
        cancel = reverse("schedule:cancel", args=[event.pk])
        detail = reverse("schedule:detail", args=[event.pk])
        self.client.force_login(self.staff)
        self.assertNotContains(self.client.get(detail), cancel)
        self.assertEqual(self.client.get(cancel).status_code, 403)
        self.assertEqual(self.client.post(cancel, {"version": 1}).status_code, 403)
        self.client.force_login(self.member)
        self.assertContains(self.client.get(detail), "イベントを中止する")
        self.assertContains(self.client.get(cancel), "イベントを中止しますか？")
        self.assertContains(self.client.post(cancel, {"version": 0}), "最新の内容", status_code=409)
        event.refresh_from_db()
        self.assertEqual(event.state, CalendarEvent.State.CONFIRMED)

        for _attempt in range(2):
            self.assertRedirects(self.client.post(cancel, {"version": 1}), detail)
        event.refresh_from_db()
        self.assertEqual(event.state, CalendarEvent.State.CANCELED)
        self.assertEqual(event.version, 2)
        self.assertEqual(AuditEvent.objects.filter(action="calendar_event.canceled").count(), 1)
        self.assertNotContains(self.client.get(detail), "イベントを中止する")
        response = self.client.get(reverse("schedule:index"), {"date": "2026-11-30"})
        self.assertContains(response, "中止テストの予定")
        self.assertContains(response, 'class="schedule-tag">中止</span>')
