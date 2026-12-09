from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.accounts.models import RoleGrant

from .models import Task, TaskAssignment


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class TaskBoardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        people = []
        for local, name, role in (
            ("primary", "主担当A", RoleGrant.Role.SJ),
            ("member", "共同担当B", RoleGrant.Role.SJ),
            ("other", "別担当C", RoleGrant.Role.SJ),
            ("staff", "職員D", RoleGrant.Role.STAFF),
        ):
            user = get_user_model().objects.create_user(
                f"{local}@example.com", "Test-account-8u2m",
                display_name=name, must_change_password=False,
            )
            RoleGrant.objects.create(user=user, role=role, granted_by=user)
            people.append(user)
        cls.owner, cls.member, cls.other, cls.staff = people

    def data(self, **extra):
        return {
            "title": "行事の資料を作る", "description": "下書きを用意",
            "status": Task.Status.IN_PROGRESS, "next_action": "一覧を確認",
            "help_text": "校正を手伝ってください", "due_date": "2026-12-04",
            **extra,
        }

    def make_task(self, **extra):
        self.client.force_login(self.owner)
        payload = self.data(submission_key=uuid4(), collaborators=[self.member.pk], **extra)
        response = self.client.post(reverse("tasks:create"), payload)
        self.assertEqual(response.status_code, 302, response)
        return Task.objects.get(pk=payload["submission_key"])

    def test_registration_uses_logged_in_sj_as_primary_and_staff_can_read(self):
        task = self.make_task(primary=self.other.pk)
        self.assertEqual(task.assignments.get(role=TaskAssignment.Role.PRIMARY).user, self.owner)
        self.assertTrue(task.assignments.filter(user=self.member).exists())
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("tasks:board")+"?view=help"), task.title)
        self.assertContains(self.client.get(reverse("tasks:detail", args=[task.pk])), task.help_text)
        self.assertEqual(self.client.get(reverse("tasks:create")).status_code, 403)
        self.assertEqual(self.client.get(reverse("tasks:edit", args=[task.pk])).status_code, 403)

    def test_collaborator_updates_progress_but_cannot_transfer_primary(self):
        task = self.make_task()
        self.client.force_login(self.member)
        url = reverse("tasks:edit", args=[task.pk])
        self.assertEqual(self.client.post(url, self.data(
            status=Task.Status.WAITING, next_action="職員に確認", version=1,
            primary=self.other.pk, collaborators=[],
        )).status_code, 302)
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.WAITING)
        self.assertEqual(task.assignments.get(role=TaskAssignment.Role.PRIMARY).user, self.owner)
        self.assertEqual(task.updates.first().next_action, "職員に確認")
        self.assertEqual(self.client.post(url, self.data(version=1)).status_code, 409)

    def test_primary_can_transfer_and_unassigned_sj_cannot_edit(self):
        task = self.make_task()
        url = reverse("tasks:edit", args=[task.pk])
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url, self.data(version=1)).status_code, 403)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(url, self.data(
            version=1, primary=self.member.pk, collaborators=[self.owner.pk],
        )).status_code, 302)
        self.assertEqual(task.assignments.get(role=TaskAssignment.Role.PRIMARY).user, self.member)
        self.assertTrue(task.assignments.filter(user=self.owner, role=TaskAssignment.Role.COLLABORATOR).exists())

    def test_workload_counts_open_assignments_and_shows_availability(self):
        self.make_task()
        self.make_task(status=Task.Status.DONE)
        self.client.force_login(self.member)
        self.assertEqual(self.client.post(reverse("tasks:availability"), {
            "status": "discuss", "note": "午後なら依頼を確認できます",
        }).status_code, 302)

        self.client.force_login(self.staff)
        response = self.client.get(reverse("tasks:workload"))
        rows = {row.member.pk: (row.member.primary_count, row.member.collaborator_count) for row in response.context["rows"]}
        self.assertEqual(rows[self.owner.pk], (1, 0))
        self.assertEqual(rows[self.member.pk], (0, 1))
        self.assertContains(response, "午後なら依頼を確認できます")

    def test_repeated_create_does_not_duplicate_tasks(self):
        self.client.force_login(self.owner)
        uri = reverse("tasks:create")
        payload = self.data(submission_key=uuid4())
        self.assertEqual(self.client.post(uri, payload).url, self.client.post(uri, payload).url)
        self.assertEqual(Task.objects.count(), 1)
