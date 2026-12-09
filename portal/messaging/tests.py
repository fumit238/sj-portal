from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.shortcuts import render
from django.test import TestCase
from django.urls import reverse

from portal.accounts.models import RoleGrant
from portal.collaboration.models import AuditEvent, Notification

from .forms import MAX_ATTACHMENT_SIZE
from .models import Conversation, ConversationRead, Message, MessageAttachment
from .services import mark_conversation_read, reply_message


class MessagingTests(TestCase):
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

    def start(self, *, body="初回の個別本文。", data=None):
        self.client.force_login(self.staff)
        result = self.client.post(reverse("messaging:start"), {
            "recipient": self.member.pk, "body": body, "client_key": uuid4(), **(data or {}),
        })
        self.assertEqual(result.status_code, 302)
        return Conversation.objects.get(), result.url

    def test_staff_starts_sj_replies_and_send_retry_is_idempotent(self):
        key = uuid4()
        first, url = self.start(data={"client_key": key})
        again, new_url = self.start(data={"client_key": key})
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(url, new_url)
        self.assertEqual(Message.objects.count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action="message.sent").count(), 1)
        self.client.force_login(self.member)
        home = self.client.get(reverse("home"))
        self.assertContains(home, "個別メッセージ")
        self.assertContains(home, "通知一覧（未読 1 件）")
        # 方針：SJ からも職員宛てに新しい会話を始められる（宛先は職員だけ）
        start_page = self.client.get(reverse("messaging:start"))
        self.assertContains(start_page, "職員A")
        self.assertNotContains(start_page, "SJ B")
        self.assertContains(self.client.get(reverse("messaging:index")), "未読")
        inbox = reverse("announcements:notifications")
        self.assertContains(self.client.get(inbox), url)
        self.assertNotContains(self.client.get(inbox), "初回の個別本文。")
        self.assertContains(self.client.get(url), "初回の個別本文。")
        self.assertNotContains(self.client.get(reverse("messaging:index")), "未読")

        data = {"body": "返信しました。", "client_key": uuid4()}
        for _attempt in range(2):
            self.assertRedirects(self.client.post(url, data), url, fetch_redirect_response=False)
        self.assertEqual(list(first.messages.values_list("seq", flat=True)), [1, 2])
        self.assertEqual(Notification.objects.filter(kind=Notification.Kind.MESSAGE_RECEIVED).count(), 2)
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(inbox), url)
        self.assertNotContains(self.client.get(inbox), "返信しました。")
        self.assertContains(self.client.get(url), "返信しました。")
        self.assertFalse(Notification.objects.filter(read_at__isnull=True).exists())

    def test_attachment_and_thread_are_limited_to_participants(self):
        raw = b"%PDF-1.4 local test"
        attachment = SimpleUploadedFile("打ち合わせ.pdf", raw, content_type="application/pdf")
        conversation, thread = self.start(body="", data={"attachment": attachment})
        message = conversation.messages.get()
        download = reverse("messaging:download", args=[conversation.pk, message.pk])
        self.assertContains(self.client.get(thread), "打ち合わせ.pdf")
        self.assertEqual(self.client.get(download).content, raw)
        for user in (self.other_staff, self.other_member):
            self.client.force_login(user)
            self.assertEqual(self.client.get(thread).status_code, 404)
            self.assertEqual(self.client.post(thread, {"body": "無関係", "client_key": uuid4()}).status_code, 404)
            self.assertEqual(self.client.get(download).status_code, 404)
            self.assertNotContains(self.client.get(reverse("messaging:index")), thread)
        self.client.force_login(self.member)
        response = self.client.get(download)
        self.assertEqual(response.content, raw)
        self.assertEqual(response["Content-Type"], "application/octet-stream")
        self.assertTrue(response["Content-Disposition"].startswith("attachment;"))
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertIn("no-store", response["Cache-Control"])

    def test_form_validation_and_inactive_recipients(self):
        self.client.force_login(self.staff)
        start = reverse("messaging:start")
        data = {"recipient": self.member.pk, "client_key": uuid4()}
        self.assertContains(self.client.post(start, data), "メッセージを入力するか、ファイルを添付")
        file = SimpleUploadedFile("file.html", b"just a test")
        self.assertContains(self.client.post(start, {**data, "attachment": file}), "案内にある形式")
        oversized = SimpleUploadedFile("file.pdf", b"x" * (MAX_ATTACHMENT_SIZE + 1))
        self.assertContains(self.client.post(start, {**data, "attachment": oversized}), "5 MB以内")
        self.assertFalse(Conversation.objects.exists())
        conversation, thread = self.start()
        get_user_model().objects.filter(pk=self.member.pk).update(is_active=False)
        self.assertContains(self.client.get(thread), "現在メッセージを送信できません")
        self.assertEqual(self.client.post(thread, {"body": "未送信", "client_key": uuid4()}).status_code, 409)
        self.assertEqual(conversation.messages.count(), 1)

    def test_new_message_during_render_remains_unread(self):
        conversation, thread = self.start()
        self.client.force_login(self.member)

        def render_and_send(*args, **kwargs):
            response = render(*args, **kwargs)
            reply_message(conversation, self.staff, client_key=uuid4(), body="表示の後に届きました。", attachment=None)
            return response

        with patch("portal.messaging.views.render", side_effect=render_and_send):
            response = self.client.get(thread)
        self.assertNotContains(response, "表示の後に届きました。")
        self.assertEqual(ConversationRead.objects.get(user=self.member).last_read_seq, 1)
        self.assertEqual(Notification.objects.filter(recipient=self.member, read_at__isnull=True).count(), 1)
        self.assertContains(self.client.get(thread), "表示の後に届きました。")
        mark_conversation_read(conversation, self.member, 1)
        self.assertEqual(ConversationRead.objects.get(user=self.member).last_read_seq, 2)

    def test_send_rolls_back_attachment_and_sequence_if_notification_fails(self):
        first, thread = self.start()
        upload = SimpleUploadedFile("memo.txt", b"example", content_type="text/plain")
        with patch("portal.messaging.services.Notification.objects.create", side_effect=RuntimeError("notify failed")):
            with self.assertRaisesMessage(RuntimeError, "notify failed"):
                self.client.post(thread, {"attachment": upload, "client_key": uuid4()})
        first.refresh_from_db()
        self.assertEqual(first.last_seq, 1)
        self.assertEqual(first.messages.count(), 1)
        self.assertFalse(MessageAttachment.objects.exists())
