from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.accounts.models import RoleGrant
from portal.tasks.models import Task, TaskAssignment, TaskUpdate

from .models import DailyReport


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ReportTaskUpdateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        accounts = []
        for identifier, name, role in (
            ("writer", "日報作成者", RoleGrant.Role.SJ),
            ("other", "別担当者", RoleGrant.Role.SJ),
            ("reader", "閲覧者", None),
        ):
            user = get_user_model().objects.create_user(
                f"{identifier}@example.com", "Local-task-report-32a",
                display_name=name, must_change_password=False,
            )
            if role:
                RoleGrant.objects.create(user=user, role=role, granted_by=user)
            accounts.append(user)
        cls.writer, cls.other, cls.reader = accounts
        cls.own = Task.objects.create(title="自分の業務", created_by=cls.writer)
        cls.shared = Task.objects.create(title="共同の業務", created_by=cls.other)
        cls.unassigned = Task.objects.create(title="別の人の業務", created_by=cls.other)
        TaskAssignment.objects.bulk_create([
            TaskAssignment(task=cls.own, user=cls.writer, role=TaskAssignment.Role.PRIMARY),
            TaskAssignment(task=cls.shared, user=cls.other, role=TaskAssignment.Role.PRIMARY),
            TaskAssignment(task=cls.shared, user=cls.writer, role=TaskAssignment.Role.COLLABORATOR),
            TaskAssignment(task=cls.unassigned, user=cls.other, role=TaskAssignment.Role.PRIMARY),
        ])

    def setUp(self):
        self.client.force_login(self.writer)
        self.url = reverse("reports:create")

    def payload(self, *tasks, **changes):
        fields = {
            "work_date": "2025-09-10", "start_time": "09:30", "end_time": "11:00",
            "work_summary": "午前中に資料を確認", "handover": "引き継ぎの内容",
            "submission_key": uuid4(), "progress-TOTAL_FORMS": len(tasks),
            "progress-INITIAL_FORMS": len(tasks),
        }
        for index, task in enumerate(tasks):
            prefix = f"progress-{index}"
            fields.update({
                f"{prefix}-task_id": str(task.pk),
                f"{prefix}-include": "on",
                f"{prefix}-version": task.version,
                f"{prefix}-status": Task.Status.WAITING,
                f"{prefix}-next_action": f"担当者に確認 {index}",
            })
        return fields | changes

    def test_only_unfinished_assigned_tasks_are_listed(self):
        page = self.client.get(self.url)
        self.assertContains(page, self.own.title)
        self.assertContains(page, self.shared.title)
        self.assertNotContains(page, self.unassigned.title)
        Task.objects.filter(pk=self.shared.pk).update(status=Task.Status.DONE)
        self.assertNotContains(self.client.get(self.url), self.shared.title)

    def test_saving_report_updates_multiple_tasks_and_replays_safely(self):
        payload = self.payload(self.own, self.shared)
        first = self.client.post(self.url, payload)
        second = self.client.post(self.url, payload)
        report = DailyReport.objects.get()
        self.assertRedirects(first, reverse("reports:detail", args=[report.pk]))
        self.assertEqual(first.url, second.url)
        self.assertEqual(report.task_updates.count(), 2)
        for task, next_action in ((self.own, "担当者に確認 0"), (self.shared, "担当者に確認 1")):
            task.refresh_from_db()
            self.assertEqual(task.version, 2)
            self.assertEqual(task.status, Task.Status.WAITING)
            self.assertEqual(task.next_action, next_action)
        detail = self.client.get(reverse("tasks:detail", args=[self.own.pk]))
        self.assertContains(detail, reverse("reports:detail", args=[report.pk]))
        self.assertContains(self.client.get(first.url), "この日報に記録した業務")

        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(first.url).status_code, 403)

    def test_conflict_keeps_report_input_and_report_only_can_be_saved(self):
        payload = self.payload(self.own, self.shared)
        Task.objects.filter(pk=self.shared.pk).update(version=2, next_action="別の人が更新")
        conflict = self.client.post(self.url, payload)
        self.assertContains(conflict, payload["work_summary"], status_code=409)
        self.assertContains(conflict, "日報だけ保存", status_code=409)
        self.assertFalse(DailyReport.objects.exists())
        self.assertFalse(TaskUpdate.objects.exists())
        self.own.refresh_from_db()
        self.assertEqual(self.own.status, Task.Status.NOT_STARTED)

        self.assertEqual(self.client.post(self.url, payload | {"action": "report_only"}).status_code, 302)
        self.assertEqual(DailyReport.objects.get().work_summary, payload["work_summary"])
        self.assertFalse(TaskUpdate.objects.exists())

    def test_forged_unassigned_selection_is_rejected_without_partial_write(self):
        result = self.client.post(self.url, self.payload(self.own, self.unassigned))
        self.assertEqual(result.status_code, 409)
        self.assertFalse(DailyReport.objects.exists())
        self.assertFalse(TaskUpdate.objects.exists())
        self.own.refresh_from_db()
        self.assertEqual(self.own.version, 1)

    def test_correction_never_reapplies_the_original_task_changes(self):
        response = self.client.post(self.url, self.payload(self.own))
        self.assertEqual(response.status_code, 302, response)
        report = DailyReport.objects.get()
        Task.objects.filter(pk=self.own.pk).update(status=Task.Status.DONE, version=3)
        result = self.client.post(
            reverse("reports:correct", args=[report.pk]),
            self.payload(self.own, work_summary="日報だけ訂正", revision_no=1),
        )
        self.assertEqual(result.status_code, 302)
        self.own.refresh_from_db()
        self.assertEqual(self.own.status, Task.Status.DONE)
        self.assertEqual(self.own.version, 3)
        self.assertEqual(report.task_updates.count(), 1)

    def test_duplicate_selected_task_is_rejected(self):
        result = self.client.post(self.url, self.payload(self.own, self.own))
        self.assertContains(result, "同じ業務は一度だけ")
        self.assertFalse(DailyReport.objects.exists())
