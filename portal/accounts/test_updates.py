"""ポータルの更新（新しい版の案内・職員の更新画面・ダウンロードの確認）のテスト。"""

import hashlib
import io
import json
import shutil
import tempfile
import urllib.error
import zipfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.collaboration.models import AuditEvent

from . import updates
from .models import RoleGrant


ASSETS = "https://api.github.com/repos/example/sj-portal/releases/assets/"


def _release_json(version="9.1", with_assets=True, notes="・日報の画面を改善"):
    assets = []
    if with_assets:
        assets = [
            {"name": f"SJPortal-{version}.zip", "url": f"{ASSETS}1", "size": 100},
            {"name": f"SJPortal-{version}.zip.sha256", "url": f"{ASSETS}2", "size": 64},
        ]
    return {
        "tag_name": f"v{version}", "name": f"SJ業務ポータル {version}", "body": notes,
        "published_at": "2026-12-10T00:00:00Z", "html_url": "https://github.com/example/sj-portal/releases/tag/v9.1",
        "assets": assets,
    }


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def _package(version, *, root="SJPortal", extra=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"{root}/manage.py", "")
        archive.writestr(f"{root}/windows/setup.ps1", "")
        archive.writestr(f"{root}/config/settings.py", f'APP_VERSION = "{version}"\n')
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


class UpdateTestBase(TestCase):
    def setUp(self):
        self.data_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.data_dir, ignore_errors=True)
        override = override_settings(
            DATA_DIR=self.data_dir, APP_VERSION="9.0", PORTAL_UPDATE_REPO="example/sj-portal", PORTAL_UPDATE_TOKEN="",
        )
        override.enable()
        self.addCleanup(override.disable)

    def write_check(self, version="9.1", with_assets=True, **release):
        with patch("urllib.request.urlopen", return_value=_Response(json.dumps(_release_json(version, with_assets, **release)).encode())):
            return updates.check_for_update()


class VersionTests(UpdateTestBase):
    def test_compares_versions_by_number(self):
        self.assertTrue(updates.is_newer("2.10", "2.9"))
        self.assertTrue(updates.is_newer("v2.1", "2.0"))
        self.assertTrue(updates.is_newer("2.0.1", "2.0"))
        self.assertFalse(updates.is_newer("2.0", "2.0.0"))
        self.assertFalse(updates.is_newer("1.9", "2.0"))
        self.assertFalse(updates.is_newer("latest", "2.0"))

    def test_check_saves_latest_release_and_finds_newer_version(self):
        state = self.write_check("9.1")
        self.assertIsNone(state["error"])
        release = updates.available_release()
        self.assertEqual(release["version"], "9.1")
        self.assertEqual(release["zip_url"], f"{ASSETS}1")
        self.assertTrue(updates.installable(release))
        self.assertFalse(updates.check_is_due())

    def test_same_or_older_version_is_not_offered(self):
        self.write_check("9.0")
        self.assertIsNone(updates.available_release())

    def test_release_without_package_is_shown_but_not_installable(self):
        self.write_check("9.1", with_assets=False)
        release = updates.available_release()
        self.assertEqual(release["version"], "9.1")
        self.assertFalse(updates.installable(release))

    def test_failed_check_keeps_previous_result_and_explains(self):
        self.write_check("9.1")
        error = urllib.error.HTTPError("https://api.github.com", 404, "Not Found", {}, None)
        with patch("urllib.request.urlopen", side_effect=error):
            state = updates.check_for_update()
        self.assertIn("PORTAL_UPDATE_TOKEN", state["error"])
        self.assertEqual(updates.available_release()["version"], "9.1")

    def test_token_is_sent_only_when_configured(self):
        with patch("urllib.request.urlopen", return_value=_Response(json.dumps(_release_json()).encode())) as opened:
            updates.fetch_latest_release()
        self.assertIsNone(opened.call_args.args[0].get_header("Authorization"))
        with override_settings(PORTAL_UPDATE_TOKEN="read-only-token"), \
                patch("urllib.request.urlopen", return_value=_Response(json.dumps(_release_json()).encode())) as opened:
            updates.fetch_latest_release()
        self.assertEqual(opened.call_args.args[0].get_header("Authorization"), "Bearer read-only-token")

    def test_check_command_only_asks_github_when_due(self):
        with patch.object(updates, "fetch_latest_release", return_value=_release_json()) as fetch:
            fetch.return_value = {"version": "9.1", "zip_url": None, "sha256_url": None}
            call_command("portal_update", "check", stdout=io.StringIO())
            call_command("portal_update", "check", stdout=io.StringIO())
            self.assertEqual(fetch.call_count, 1)
            call_command("portal_update", "check", "--force", stdout=io.StringIO())
            self.assertEqual(fetch.call_count, 2)


class DownloadTests(UpdateTestBase):
    def request_update(self, version="9.1"):
        updates._write_json("request.json", {
            "version": version, "zip_url": f"{ASSETS}1", "sha256_url": f"{ASSETS}2",
        })

    def fake_download(self, package, checksum=None):
        def download(url, destination, **kwargs):
            data = package if url.endswith("/1") else (checksum or hashlib.sha256(package).hexdigest()).encode()
            Path(destination).write_bytes(data)
            return Path(destination)
        return patch.object(updates, "_download", side_effect=download)

    def test_downloads_checks_sha256_and_extracts(self):
        self.request_update()
        with self.fake_download(_package("9.1")):
            folder = updates.download_requested(self.data_dir / "work")
        self.assertTrue((folder / "manage.py").exists())

    def test_rejects_package_with_wrong_checksum(self):
        self.request_update()
        with self.fake_download(_package("9.1"), checksum="0" * 64), self.assertRaisesMessage(updates.UpdateError, "SHA-256"):
            updates.download_requested(self.data_dir / "work")

    def test_rejects_package_of_another_version(self):
        self.request_update("9.1")
        with self.fake_download(_package("9.2")), self.assertRaisesMessage(updates.UpdateError, "選んだ版"):
            updates.download_requested(self.data_dir / "work")

    def test_rejects_paths_outside_the_folder(self):
        self.request_update()
        with self.fake_download(_package("9.1", extra={"../evil.txt": "x"})), \
                self.assertRaisesMessage(updates.UpdateError, "正しくない場所"):
            updates.download_requested(self.data_dir / "work")
        self.assertFalse((self.data_dir / "evil.txt").exists())

    def test_rejects_download_address_of_another_repository(self):
        updates._write_json("request.json", {
            "version": "9.1", "zip_url": "https://example.com/SJPortal-9.1.zip", "sha256_url": f"{ASSETS}2",
        })
        with self.assertRaisesMessage(updates.UpdateError, "設定されたリポジトリ"):
            updates.download_requested(self.data_dir / "work")

    def test_token_is_not_forwarded_to_the_file_server(self):
        redirect = urllib.error.HTTPError(f"{ASSETS}1", 302, "Found", {"Location": "https://files.example.net/pkg?sig=1"}, None)
        opener = patch("urllib.request.build_opener")
        with opener as build, patch("urllib.request.urlopen", return_value=_Response(b"zip")) as fetch:
            build.return_value.open.side_effect = redirect
            updates._download(f"{ASSETS}1", self.data_dir / "pkg.zip", token="secret-token")
        first = build.return_value.open.call_args.args[0]
        self.assertEqual(first.get_header("Authorization"), "Bearer secret-token")
        second = fetch.call_args.args[0]
        self.assertEqual(second.full_url, "https://files.example.net/pkg?sig=1")
        self.assertIsNone(second.get_header("Authorization"))
        self.assertEqual((self.data_dir / "pkg.zip").read_bytes(), b"zip")


class UpdateScreenTests(UpdateTestBase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.staff = users.create_user(email="staff@example.org", display_name="職員A", must_change_password=False, password="x")
        cls.sj = users.create_user(login_id="sj01", display_name="SJ A", must_change_password=False, password="x")
        RoleGrant.objects.create(user=cls.staff, role=RoleGrant.Role.STAFF, granted_by=cls.staff)
        RoleGrant.objects.create(user=cls.sj, role=RoleGrant.Role.SJ, granted_by=cls.staff)

    def test_only_staff_can_open_update_screen(self):
        self.client.force_login(self.sj)
        self.assertEqual(self.client.get(reverse("accounts:portal_update")).status_code, 403)
        self.assertEqual(self.client.get(reverse("accounts:portal_update_status")).status_code, 403)
        self.assertEqual(self.client.post(reverse("accounts:portal_update"), {"action": "check"}).status_code, 403)

    def test_staff_sees_new_version_on_home_and_update_screen(self):
        self.write_check("9.1")
        self.client.force_login(self.staff)
        home = self.client.get(reverse("home"))
        self.assertContains(home, "ポータルの新しい版（9.1）があります。")
        self.assertContains(home, reverse("accounts:portal_update"))
        with patch.object(updates, "automatic_updates_supported", return_value=True):
            page = self.client.get(reverse("accounts:portal_update"))
        self.assertContains(page, "9.1 に更新する")
        self.assertContains(page, "日報の画面を改善")

    def test_staff_sees_update_button_at_top_right_on_every_page(self):
        self.write_check("9.1")
        self.client.force_login(self.staff)
        page = self.client.get(reverse("reports:list"))
        self.assertContains(page, "data-update-menu")
        self.assertContains(page, "新しい版 9.1 があります")
        self.assertContains(page, '<input type="hidden" name="version" value="9.1">', html=False)
        self.assertContains(page, "日報の画面を改善")

    def test_update_button_shows_progress_while_updating(self):
        self.write_check("9.1")
        updates._write_json("progress.json", {"state": "installing", "at": "2999-01-01T00:00:00+00:00"})
        self.client.force_login(self.staff)
        page = self.client.get(reverse("reports:list"))
        self.assertContains(page, "ポータルを更新しています")
        self.assertNotContains(page, "今すぐ更新する")

    def test_no_update_button_when_up_to_date(self):
        self.write_check("9.0")
        self.client.force_login(self.staff)
        self.assertNotContains(self.client.get(reverse("reports:list")), "data-update-menu")

    def test_release_notes_show_bold_without_markdown_marks(self):
        from portal.accounts.templatetags.portal_ui import release_notes, release_notes_plain

        notes = "- **右上の「更新」ボタン**：`APP_VERSION` を上げる <script>"
        self.assertEqual(
            release_notes(notes),
            "- <strong>右上の「更新」ボタン</strong>：<code>APP_VERSION</code> を上げる &lt;script&gt;",
        )
        self.assertEqual(release_notes_plain(notes), "- 右上の「更新」ボタン：APP_VERSION を上げる <script>")
        self.write_check("9.1", notes=notes)
        self.client.force_login(self.staff)
        page = self.client.get(reverse("accounts:portal_update"))
        self.assertContains(page, "<strong>右上の「更新」ボタン</strong>")
        self.assertNotContains(page, "**右上")
        self.assertContains(page, "を上げる &lt;script&gt;")  # 変更内容の中の記号は、そのまま文字として出る

    def test_sj_does_not_see_server_update_notice(self):
        self.write_check("9.1")
        self.client.force_login(self.sj)
        page = self.client.get(reverse("home"))
        self.assertNotContains(page, "ポータルの新しい版")
        self.assertNotContains(page, "data-update-menu")

    def test_without_update_task_screen_explains_manual_update(self):
        self.write_check("9.1")
        self.client.force_login(self.staff)
        with patch.object(updates, "automatic_updates_supported", return_value=False):
            page = self.client.get(reverse("accounts:portal_update"))
        self.assertContains(page, "セットアップ・更新.bat")
        self.assertNotContains(page, "9.1 に更新する")

    def test_starting_update_writes_request_and_runs_task(self):
        self.write_check("9.1")
        self.client.force_login(self.staff)
        completed = type("Done", (), {"returncode": 0, "stderr": b""})()
        with patch.object(updates, "automatic_updates_supported", return_value=True), \
                patch("subprocess.run", return_value=completed) as run:
            response = self.client.post(reverse("accounts:portal_update"), {"action": "start", "version": "9.1"})
        self.assertRedirects(response, reverse("accounts:portal_update"))
        self.assertEqual(run.call_args.args[0], ["schtasks", "/Run", "/TN", updates.UPDATE_TASK])
        request = json.loads((self.data_dir / "update" / "request.json").read_text(encoding="utf-8"))
        self.assertEqual(request["version"], "9.1")
        self.assertEqual(request["zip_url"], f"{ASSETS}1")
        self.assertTrue(AuditEvent.objects.filter(action="portal.update_started", actor=self.staff).exists())
        status = self.client.get(reverse("accounts:portal_update_status")).json()
        self.assertTrue(status["running"])
        self.assertEqual(status["state"], "queued")

    def test_cannot_start_a_version_that_is_not_offered(self):
        self.write_check("9.1")
        self.client.force_login(self.staff)
        with patch("subprocess.run") as run:
            self.client.post(reverse("accounts:portal_update"), {"action": "start", "version": "9.9"})
        run.assert_not_called()
        self.assertFalse((self.data_dir / "update" / "request.json").exists())

    def test_cannot_start_while_another_update_runs(self):
        self.write_check("9.1")
        updates._write_json("progress.json", {"state": "installing", "at": "2999-01-01T00:00:00+00:00"})
        self.client.force_login(self.staff)
        with patch.object(updates, "automatic_updates_supported", return_value=True), patch("subprocess.run") as run:
            response = self.client.post(reverse("accounts:portal_update"), {"action": "start", "version": "9.1"}, follow=True)
        run.assert_not_called()
        self.assertContains(response, "いま更新の途中です")

    def test_old_unfinished_progress_is_reported_as_stalled(self):
        updates._write_json("progress.json", {"state": "installing", "at": "2020-01-01T00:00:00+09:00"})
        self.assertEqual(updates.read_progress()["state"], "stalled")
        self.assertFalse(updates.update_running())

    def test_progress_written_by_windows_is_shown(self):
        # update.ps1 は (Get-Date).ToString("o") の形（7桁の秒の端数・時差つき）で時刻を書く
        updates._write_json("progress.json", {
            "state": "rolled_back", "message": "元の版 9.0 とデータに戻しました。", "from": "9.0", "to": "9.1",
            "at": "2999-12-09T16:00:57.4527221+09:00",
        })
        self.client.force_login(self.staff)
        page = self.client.get(reverse("accounts:portal_update"))
        self.assertContains(page, "更新できなかったため、元の版に戻しました")
        self.assertContains(page, "元の版 9.0 とデータに戻しました。")


class OpenScreenVersionTests(TestCase):
    """① 開いたままの画面：版の番号を比べて「新しい版になりました」を出すための材料。"""

    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.sj = users.create_user(login_id="sj01", display_name="SJ A", must_change_password=False, password="x")
        RoleGrant.objects.create(user=cls.sj, role=RoleGrant.Role.SJ, granted_by=cls.sj)

    @override_settings(APP_VERSION="9.0")
    def test_page_and_polling_carry_the_running_version(self):
        self.client.force_login(self.sj)
        page = self.client.get(reverse("home"))
        self.assertContains(page, 'data-app-version="9.0"')
        self.assertContains(page, "portal.css?v=9.0")
        self.assertContains(page, "portal.js?v=9.0")
        self.assertContains(page, "data-version-reload")
        self.assertEqual(self.client.get(reverse("announcements:notification_count")).json()["version"], "9.0")
        self.client.logout()
        self.assertEqual(self.client.get(reverse("announcements:notification_count")).json()["version"], "9.0")
