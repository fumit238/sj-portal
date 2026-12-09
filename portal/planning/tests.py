from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.accounts.models import RoleGrant
from portal.collaboration.models import AuditEvent
from portal.tasks.models import Task

from .models import Project


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ProjectWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.member = users.create_user(login_id="sj101", display_name="SJ担当", must_change_password=False)
        cls.staff = users.create_user(email="staff@example.org", display_name="職員", must_change_password=False)
        cls.visitor = users.create_user(email="visitor@example.org", display_name="閲覧外", must_change_password=False)
        RoleGrant.objects.create(user=cls.member, role=RoleGrant.Role.SJ, granted_by=cls.staff)
        RoleGrant.objects.create(user=cls.staff, role=RoleGrant.Role.STAFF, granted_by=cls.staff)

    def project_data(self, **extra):
        return {"name": "面接対策会", "summary": "面接を練習する", "stage": Project.Stage.IDEA, **extra}

    def test_create_is_idempotent_and_ownership_is_server_assigned(self):
        self.client.force_login(self.staff)
        url = reverse("planning:create")
        project_id = uuid4()
        data = self.project_data(submission_key=project_id, owner=self.member.pk, target_on="2026-12-10")
        detail = reverse("planning:detail", args=[project_id])
        self.assertRedirects(self.client.post(url, data), detail)
        self.assertRedirects(self.client.post(url, data), detail)
        self.assertEqual(Project.objects.get(pk=project_id).owner, self.staff)
        self.assertEqual(AuditEvent.objects.filter(action="project.created").count(), 1)
        self.assertContains(self.client.get(reverse("planning:index")), "2026/12/10")

    def test_non_owner_can_read_but_only_owner_can_edit_and_stale_updates_fail(self):
        project = Project.objects.create(owner=self.member, name="面接対策会")
        detail = reverse("planning:detail", args=[project.pk])
        edit = reverse("planning:edit", args=[project.pk])
        data = self.project_data(stage=Project.Stage.PREPARING, version=1)
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(detail), project.name)
        self.assertNotContains(self.client.get(detail), "企画を更新")
        self.assertEqual(self.client.get(edit).status_code, 403)
        self.assertEqual(self.client.post(edit, data).status_code, 403)

        self.client.force_login(self.visitor)
        self.assertEqual(self.client.get(detail).status_code, 403)

        self.client.force_login(self.member)
        self.assertRedirects(self.client.post(edit, data), detail)
        self.assertEqual(self.client.post(edit, {**data, "name": "古い入力"}).status_code, 409)
        project.refresh_from_db()
        self.assertEqual(project.name, "面接対策会")
        self.assertEqual(project.stage, Project.Stage.PREPARING)
        self.assertEqual(project.version, 2)
        self.assertEqual(AuditEvent.objects.filter(action="project.updated").count(), 1)

    def test_task_links_both_ways_and_missing_project_field_preserves_link(self):
        project = Project.objects.create(owner=self.staff, name="面接対策会")
        self.client.force_login(self.member)
        self.assertContains(self.client.get(reverse("home")), reverse("planning:index"))
        create = reverse("tasks:create")
        response = self.client.get(create, {"project": project.pk})
        self.assertEqual(response.context["form"].initial["project"], str(project.pk))

        task_id = uuid4()
        data = {"title": "練習資料を作る", "status": Task.Status.NOT_STARTED}
        task_url = reverse("tasks:detail", args=[task_id])
        project_url = reverse("planning:detail", args=[project.pk])
        self.assertRedirects(self.client.post(create, {**data, "project": project.pk, "submission_key": task_id}), task_url)
        self.assertContains(self.client.get(task_url), project_url)
        self.assertContains(self.client.get(project_url), task_url)

        edit = reverse("tasks:edit", args=[task_id])
        self.assertRedirects(self.client.post(edit, {**data, "version": 1, "primary": self.member.pk}), task_url)
        self.assertEqual(Task.objects.get(pk=task_id).project, project)
        self.assertRedirects(self.client.post(edit, {**data, "version": 1, "primary": self.member.pk, "project": ""}), task_url)
        self.assertIsNone(Task.objects.get(pk=task_id).project)
