from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import RoleGrant
from portal.collaboration.models import Notification
from portal.tasks.models import Task, TaskAssignment, TaskUpdate

from .models import WorkRequest, WorkRequestEvent


class WorkRequestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.staff = users.create_user(email="staff@example.org", display_name="職員A", must_change_password=False)
        cls.other_staff = users.create_user(email="other@example.org", display_name="職員B", must_change_password=False)
        cls.member = users.create_user(login_id="sj01", display_name="SJ A", must_change_password=False)
        cls.other_member = users.create_user(login_id="sj02", display_name="SJ B", must_change_password=False)
        for user in (cls.staff, cls.other_staff):
            RoleGrant.objects.create(user=user, role=RoleGrant.Role.STAFF, granted_by=cls.staff)
        for user in (cls.member, cls.other_member):
            RoleGrant.objects.create(user=user, role=RoleGrant.Role.SJ, granted_by=cls.staff)

    def url(self, work_request, page="detail"):
        return reverse(f"work_requests:{page}", args=[work_request.pk])

    def draft(self, **fields):
        return WorkRequest.objects.create(
            requester=self.staff, recipient=self.member, share_title="面接会の資料", private_detail="非公開の依頼本文。",
            **fields,
        )

    def act(self, item, user, action, *, version=None, **fields):
        self.client.force_login(user)
        return self.client.post(self.url(item, "act"), {
            "action": action, "version": item.version if version is None else version, **fields,
        })

    def send(self, item):
        self.assertRedirects(self.act(item, self.staff, "send"), self.url(item))
        item.refresh_from_db()

    def test_create_and_validate_deadlines(self):
        create = reverse("work_requests:create")
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(create).status_code, 403)
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("home")), "業務依頼")
        self.assertContains(self.client.get(create), "SJ A（sj01）")
        key = uuid4()
        data = {"recipient": self.member.pk, "share_title": "公開用の業務名", "private_detail": "限定本文", "submission_key": key}
        reply = timezone.localtime(timezone.now() + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
        self.assertContains(
            self.client.post(create, {**data, "reply_due_at": reply, "work_due_date": timezone.localdate()}),
            "返答期限は作業期限の日までに設定してください。",
        )
        response = self.client.post(create, data)
        self.assertEqual(response.url, self.client.post(create, data).url)
        item = WorkRequest.objects.get(pk=key)
        self.assertEqual(item.status, WorkRequest.Status.DRAFT)
        self.assertEqual(item.events.count(), 1)
        self.assertFalse(Notification.objects.exists())

    def test_send_and_accept_once_without_exposing_private_body(self):
        item = self.draft(work_due_date=timezone.localdate() + timedelta(days=2), estimated_minutes=45)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.url(item)).status_code, 404)
        self.send(item)
        self.assertEqual(Notification.objects.get().recipient_id, self.member.pk)
        inbox = reverse("announcements:notifications")

        self.client.force_login(self.other_member)
        self.assertEqual(self.client.get(self.url(item)).status_code, 404)
        self.assertNotContains(self.client.get(inbox), item.share_title)
        self.assertEqual(self.act(item, self.other_member, "accept").status_code, 404)

        # 方針：職員は課内の送信済みの依頼を本文まで閲覧できる。操作は依頼した職員だけ
        self.client.force_login(self.other_staff)
        self.assertContains(self.client.get(self.url(item)), item.private_detail)
        self.assertNotContains(self.client.get(inbox), item.share_title)
        self.assertEqual(self.act(item, self.other_staff, "accept").status_code, 404)

        self.client.force_login(self.member)
        self.assertContains(self.client.get(inbox), "新しい業務依頼")
        self.assertNotContains(self.client.get(inbox), item.private_detail)
        self.assertContains(self.client.get(self.url(item)), item.private_detail)
        self.assertIsNotNone(Notification.objects.get().read_at)

        self.assertEqual(self.act(item, self.staff, "accept").status_code, 403)
        response = self.act(item, self.member, "accept")
        item.refresh_from_db()
        self.assertRedirects(response, reverse("tasks:detail", args=[item.accepted_task_id]))
        # 引き受けた業務から、元の依頼（依頼内容）へ戻れる。依頼内容を読めない他のSJには出さない
        task_page = reverse("tasks:detail", args=[item.accepted_task_id])
        self.assertContains(self.client.get(task_page), self.url(item))
        self.client.force_login(self.other_staff)
        self.assertContains(self.client.get(task_page), self.url(item))
        self.client.force_login(self.other_member)
        self.assertNotContains(self.client.get(task_page), self.url(item))
        self.assertNotContains(self.client.get(task_page), item.private_detail)
        self.client.force_login(self.member)
        repeat = self.act(item, self.member, "accept", version=2)
        self.assertEqual(repeat.url, response.url)
        self.assertEqual(Task.objects.count(), 1)
        task = item.accepted_task
        self.assertEqual(task.status, Task.Status.NOT_STARTED)
        self.assertEqual(task.due_date, item.work_due_date)
        self.assertEqual(task.estimated_minutes, 45)
        self.assertEqual(task.description, "")
        self.assertEqual(task.assignments.get(role=TaskAssignment.Role.PRIMARY).user, self.member)
        self.assertEqual(item.events.filter(action=WorkRequestEvent.Action.ACCEPTED).count(), 1)

        self.client.force_login(self.staff)
        self.assertContains(self.client.get(inbox), "業務依頼を受諾")
        self.assertContains(self.client.get(self.url(item)), response.url)
        self.client.force_login(self.other_member)
        self.assertContains(self.client.get(response.url), item.share_title)
        self.assertNotContains(self.client.get(response.url), item.private_detail)

    def test_consult_update_and_decline(self):
        item = self.draft()
        self.send(item)
        self.assertRedirects(self.act(item, self.member, "discuss", note="曜日の変更を希望します。"), self.url(item))
        item.refresh_from_db()
        self.assertEqual(item.status, WorkRequest.Status.DISCUSSING)
        self.assertRedirects(self.act(item, self.staff, "comment", note="変更できます。"), self.url(item))
        stale_version = item.version
        self.assertRedirects(self.client.post(self.url(item, "edit"), {
            "version": item.version, "share_title": item.share_title, "private_detail": "変更後の条件", "recipient": self.other_member.pk,
        }), self.url(item))
        item.refresh_from_db()
        self.assertEqual(item.recipient, self.member)
        self.assertEqual(item.status, WorkRequest.Status.PENDING)
        self.assertEqual(self.act(item, self.member, "accept", version=stale_version).status_code, 409)
        self.assertRedirects(self.act(item, self.member, "decline", note="授業と重なります。"), self.url(item))
        item.refresh_from_db()
        self.assertEqual(item.status, WorkRequest.Status.DECLINED)
        self.assertFalse(Task.objects.exists())

    def test_cancellation_and_expired_acceptance(self):
        item = self.draft(reply_due_at=timezone.now() + timedelta(days=1))
        self.send(item)
        WorkRequest.objects.filter(pk=item.pk).update(reply_due_at=timezone.now() - timedelta(minutes=1))
        self.assertContains(self.act(item, self.member, "accept"), "返答期限を過ぎています。", status_code=409)
        item.refresh_from_db()
        self.assertEqual(item.status, WorkRequest.Status.EXPIRED)
        self.assertFalse(Task.objects.exists())

        item = self.draft()
        self.send(item)
        self.assertRedirects(self.act(item, self.staff, "cancel"), self.url(item))
        item.refresh_from_db()
        self.assertEqual(item.status, WorkRequest.Status.CANCELED)
        self.assertEqual(self.act(item, self.member, "accept").status_code, 409)

    def test_acceptance_rolls_back_task_if_notification_fails(self):
        item = self.draft()
        self.send(item)
        with patch("portal.work_requests.services.notify_other_party", side_effect=RuntimeError("notification failed")):
            with self.assertRaisesMessage(RuntimeError, "notification failed"):
                self.act(item, self.member, "accept")
        item.refresh_from_db()
        self.assertEqual(item.status, WorkRequest.Status.PENDING)
        self.assertFalse(Task.objects.exists())
        self.assertFalse(TaskUpdate.objects.exists())

    def test_deadline_command_and_progress_notices(self):
        item = self.draft(reply_due_at=timezone.now() + timedelta(hours=2))
        self.send(item)
        for _attempt in range(2):
            call_command("send_work_deadline_notices", verbosity=0)
        self.assertEqual(Notification.objects.filter(kind=Notification.Kind.WORK_REPLY_SOON).count(), 2)
        self.act(item, self.member, "accept")
        item.refresh_from_db()
        task = item.accepted_task
        task.due_date = timezone.localdate() - timedelta(days=1)
        task.save(update_fields=["due_date"])
        for _attempt in range(2):
            call_command("send_work_deadline_notices", verbosity=0)
        self.assertEqual(Notification.objects.filter(kind=Notification.Kind.TASK_DUE_LATE).count(), 2)
        self.assertContains(self.client.get(reverse("announcements:notifications")), reverse("tasks:detail", args=[task.id]))
        response = self.client.post(reverse("tasks:edit", args=[task.id]), {
            "title": task.title, "primary": self.member.pk, "version": task.version, "status": Task.Status.DONE,
            "due_date": task.due_date,
        })
        self.assertEqual(response.status_code, 302)
        notification = Notification.objects.get(kind=Notification.Kind.WORK_TASK_DONE)
        self.assertEqual(notification.recipient, self.staff)
        self.assertEqual(notification.target_id, item.pk)
