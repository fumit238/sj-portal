from datetime import date, time
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import RoleGrant
from portal.collaboration.models import AuditEvent

from .models import DailyReport


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class DailyReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = []
        for key, label, role in (
            ("writer", "担当A", RoleGrant.Role.SJ),
            ("peer", "担当B", RoleGrant.Role.SJ),
            ("staff", "職員", RoleGrant.Role.STAFF),
        ):
            actor = get_user_model().objects.create_user(
                f"{key}@example.com", "Local-Report-X12b",
                display_name=label, must_change_password=False,
            )
            RoleGrant.objects.create(user=actor, role=role, granted_by=actor)
            users.append(actor)
        cls.author, cls.peer, cls.staff = users

    def payload(self, **changes):
        return {
            "work_date": "2025-05-12",
            "start_time": "09:00",
            "end_time": "10:30",
            "work_summary": "入力時の業務内容",
            "handover": "明日の担当者は資料を確認",
            "submission_key": uuid4(),
            **changes,
        }

    def add_report(self, **changes):
        self.client.force_login(self.author)
        response = self.client.post(reverse("reports:create"), self.payload(**changes))
        self.assertEqual(response.status_code, 302, response)
        return DailyReport.objects.first()

    def test_register_and_correct_preserves_both_versions(self):
        report = self.add_report(author_id=self.peer.pk)
        self.assertEqual(report.author, self.author)
        self.assertEqual(timezone.localtime(report.reference_started_at).time(), time(9, 0))
        self.assertEqual(report.revisions.get(revision_no=1).snapshot["work_summary"], "入力時の業務内容")
        route = reverse("reports:correct", args=[report.pk])
        edit = self.client.get(route)
        self.assertContains(edit, 'value="09:00"')
        self.assertContains(edit, 'value="2025-05-12"')
        response = self.client.post(route, self.payload(work_summary="訂正後の本文", revision_no=1))
        self.assertRedirects(response, reverse("reports:detail", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.revision_no, 2)
        self.assertEqual(report.work_summary, "訂正後の本文")
        self.assertEqual(report.revisions.count(), 2)
        self.client.force_login(self.staff)
        history = self.client.get(reverse("reports:history", args=[report.pk]))
        self.assertContains(history, "入力時の業務内容")
        self.assertContains(history, "訂正後の本文")
        event = AuditEvent.objects.get(action="report.corrected")
        self.assertEqual(event.metadata["changed_fields"], ["work_summary"])
        self.assertNotIn("訂正後の本文", str(event.metadata))

    def test_other_members_can_read_current_reports_but_cannot_correct_or_read_history(self):
        report = self.add_report()
        self.client.force_login(self.peer)
        home = self.client.get(reverse("home"))
        self.assertContains(home, report.handover)
        self.assertNotContains(home, report.work_summary)
        self.assertContains(home, reverse("reports:detail", args=[report.pk]))

        listing = self.client.get(reverse("reports:list"))
        for value in (report.author.display_name, report.work_summary, report.handover, "09:00", "10:30"):
            self.assertContains(listing, value)
        listing_html = listing.content.decode()
        labels = ["出勤日", "氏名", "出勤・退勤（参考）", "本日の業務内容", "引き継ぎ・お願いしたいこと"]
        positions = [listing_html.index(f'<th scope="col" role="columnheader">{label}</th>') for label in labels]
        self.assertEqual(positions, sorted(positions))

        detail = self.client.get(reverse("reports:detail", args=[report.pk]))
        self.assertContains(detail, report.work_summary)
        self.assertNotContains(detail, reverse("reports:history", args=[report.pk]))
        self.assertNotContains(detail, reverse("reports:correct", args=[report.pk]))
        for route in ("reports:history", "reports:correct"):
            self.assertEqual(self.client.get(reverse(route, args=[report.pk])).status_code, 404)
        refused = self.client.post(
            reverse("reports:correct", args=[report.pk]),
            self.payload(work_summary="他人からの変更", revision_no=1),
        )
        self.assertEqual(refused.status_code, 404)

    def test_signed_in_user_without_roles_can_read_but_public_access_requires_login(self):
        report = self.add_report()
        self.client.logout()
        for route in (reverse("reports:list"), reverse("reports:detail", args=[report.pk])):
            response = self.client.get(route)
            self.assertIn(reverse("accounts:login"), response.url)

        reader = get_user_model().objects.create_user(
            "reader@example.com", "Local-Report-Q48d",
            display_name="閲覧者", must_change_password=False,
        )
        self.client.force_login(reader)
        self.assertEqual(self.client.get(reverse("reports:list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("reports:detail", args=[report.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("reports:create")).status_code, 403)

    def test_staff_can_read_team_reports_with_no_edit_actions(self):
        report = self.add_report()
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("reports:list")), report.author.display_name)
        detail = self.client.get(reverse("reports:detail", args=[report.pk]))
        self.assertContains(detail, report.work_summary)
        self.assertNotContains(detail, reverse("reports:correct", args=[report.pk]))
        self.assertEqual(self.client.get(reverse("reports:create")).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("reports:correct", args=[report.pk]), self.payload()).status_code,
            403,
        )

    def test_report_list_orders_newest_work_first(self):
        older = self.add_report(work_date="2025-05-11")
        newer = self.add_report(work_date="2025-05-12")
        self.client.force_login(self.staff)
        listing = self.client.get(reverse("reports:list"))
        self.assertEqual(list(listing.context["reports"]), [newer, older])

    def test_opening_another_report_does_not_consume_saved_draft_marker(self):
        other = self.add_report(work_date="2025-05-11")
        created = self.client.post(reverse("reports:create"), self.payload())
        unrelated = self.client.get(reverse("reports:detail", args=[other.pk]))
        self.assertContains(unrelated, f'data-draft-clear="report:{self.author.pk}:new:2025-05-11"')
        self.assertContains(self.client.get(created.url), f'data-draft-clear="report:{self.author.pk}:new:2025-05-12"')

    def test_repeated_create_uses_same_id_and_revision(self):
        self.client.force_login(self.author)
        payload = self.payload()
        first = self.client.post(reverse("reports:create"), payload)
        again = self.client.post(reverse("reports:create"), payload)
        self.assertEqual(first.url, again.url)
        self.assertEqual(DailyReport.objects.count(), 1)
        self.assertEqual(DailyReport.objects.get().revisions.count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action="report.created").count(), 1)

    def test_overlapping_intervals_are_rejected_but_adjacent_intervals_are_allowed(self):
        self.add_report()
        invalid = self.client.post(reverse("reports:create"), self.payload(start_time="10:00", end_time="11:00"))
        self.assertContains(invalid, "別の日報と時刻が重複")
        self.add_report(start_time="10:30", end_time="11:00")
        earlier = DailyReport.objects.get(work_date=date(2025, 5, 12), reference_started_at__hour=9)
        response = self.client.post(
            reverse("reports:correct", args=[earlier.pk]),
            self.payload(end_time="10:45", revision_no=1),
        )
        self.assertContains(response, "別の日報と時刻が重複")
        self.assertEqual(DailyReport.objects.count(), 2)

    def test_stale_correction_is_refused_and_current_record_is_intact(self):
        report = self.add_report()
        address = reverse("reports:correct", args=[report.pk])
        self.assertEqual(self.client.post(address, self.payload(work_summary="版2", revision_no=1)).status_code, 302)
        response = self.client.post(address, self.payload(work_summary="上書きしない", revision_no=1))
        self.assertContains(response, "別の画面で更新", status_code=409)
        report.refresh_from_db()
        self.assertEqual(report.work_summary, "版2")
        self.assertEqual(report.revisions.count(), 2)

    def test_bad_time_range_is_refused(self):
        self.client.force_login(self.author)
        response = self.client.post(reverse("reports:create"), self.payload(end_time="09:00"))
        self.assertContains(response, "退勤時刻は出勤時刻より後")
        self.assertFalse(DailyReport.objects.exists())
