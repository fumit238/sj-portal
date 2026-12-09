"""ポータルを、導入した直後から実際の使い方の順に、ブラウザーで最後まで操作して確かめる（通しの試験）。

GitHub Actions（.github/workflows/walkthrough.yml）が、インストーラーで入れたまっさらな Windows に対して実行する。
手元の開発用サーバーに対しても実行できる（--update-to を付けなければ、更新は試さない）。

  python e2e/walkthrough.py --base http://127.0.0.1:8000 --staff-email staff@example.test \
      --staff-password ... --out shots

各場面の画面の写真を --out に保存する（レビュー用）。途中で期待どおりでなければ、その場で止まって失敗する。
必要なもの：pip install playwright && python -m playwright install chromium
"""
import argparse
import datetime
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect, sync_playwright

DESKTOP = {"width": 1280, "height": 860}
PHONE = {"width": 390, "height": 844}


class Walk:
    def __init__(self, base, out):
        self.base = base.rstrip("/")
        self.out = Path(out)
        self.out.mkdir(parents=True, exist_ok=True)
        self.count = 0
        self.console_errors = []

    def url(self, path):
        return self.base + path

    def shot(self, page, name):
        self.count += 1
        path = self.out / f"{self.count:02d}-{name}.png"
        page.screenshot(path=str(path), full_page=True)
        print(f"  写真：{path.name}")

    def step(self, title):
        print(f"■ {title}")

    def watch(self, page, who):
        # 確認の小窓（「よろしいですか？」）は、利用者と同じく「OK」を押す。出た文は記録に残す
        def answer(dialog):
            print(f"  確認の小窓（{who}）：{dialog.message}")
            dialog.accept()
        page.on("dialog", answer)
        page.on("console", lambda m: m.type == "error" and self.console_errors.append(f"{who}: {m.text}"))
        page.on("pageerror", lambda e: self.console_errors.append(f"{who}: {e}"))


def login(page, walk, identifier, password):
    page.goto(walk.url("/"))
    expect(page).to_have_url(re.compile(r"/accounts/login/"))
    page.locator('input[name="username"]').fill(identifier)
    page.locator('input[name="password"]').fill(password)
    page.get_by_role("button", name="ログイン").click()
    page.wait_for_load_state()


def choose(select, text):
    """選択肢のうち、text を含むものを選ぶ。"""
    value = select.locator("option", has_text=text).first.get_attribute("value")
    select.select_option(value)


def staff_setup(page, walk, sj_id, sj_password):
    walk.step("職員：SJのアカウントを作る")
    page.goto(walk.url("/accounts/manage/create/"))
    walk.shot(page, "staff-member-create-empty")
    page.get_by_label("ログインID").fill(sj_id)
    page.get_by_label("表示名").fill("通し試験 学生")
    page.get_by_label("初期パスワード", exact=True).fill(sj_password)
    page.get_by_label("初期パスワード（確認）").fill(sj_password)
    page.locator("main form").last.locator('button[type="submit"]').click()
    page.wait_for_load_state()
    expect(page.locator("main")).to_contain_text(sj_id)
    walk.shot(page, "staff-member-created")

    walk.step("職員：SJ全員にお知らせを出す（下書き → 確認 → 配信）")
    page.goto(walk.url("/announcements/new/"))
    page.get_by_label("件名").fill("通し試験の連絡")
    page.get_by_label("本文").fill("明日の説明会の受付をお願いします。")
    walk.shot(page, "staff-announcement-form")
    page.get_by_role("button", name="下書きを保存して確認へ").click()
    page.wait_for_load_state()
    walk.shot(page, "staff-announcement-draft")
    page.get_by_role("button", name="SJ全員に配信する").click()
    page.wait_for_load_state()
    walk.shot(page, "staff-announcement-sent")



def staff_request(page, walk, sj_id):
    walk.step("職員：SJに業務を依頼する")
    page.goto(walk.url("/work-requests/new/"))
    choose(page.get_by_label("宛先のSJ"), sj_id)
    page.get_by_label("業務名（仕事分担表に表示）").fill("通し試験：名簿の整理")
    page.get_by_label("依頼内容").fill("説明会の参加者名簿を、学部ごとに並べ替えてください。")
    page.get_by_label("作業時間の目安（分）").fill("60")
    walk.shot(page, "staff-request-form")
    page.get_by_role("button", name="保存して依頼を送る").click()
    page.wait_for_load_state()
    expect(page.locator("main")).to_contain_text("通し試験：名簿の整理")
    walk.shot(page, "staff-request-sent")


def sj_first_login(page, walk, sj_id, first_password, new_password):
    walk.step("SJ（スマートフォン）：初めてログインして、パスワードを変える")
    login(page, walk, sj_id, first_password)
    expect(page).to_have_url(re.compile(r"/accounts/password/change/"))
    walk.shot(page, "sj-first-login-password-change")
    page.locator('input[name="old_password"]').fill(first_password)
    page.locator('input[name="new_password1"]').fill(new_password)
    page.locator('input[name="new_password2"]').fill(new_password)
    page.get_by_role("button", name="変更する").click()
    page.wait_for_load_state()
    expect(page).not_to_have_url(re.compile(r"/password/change/"))
    walk.shot(page, "sj-home")

    walk.step("SJ：通知と連絡を読む")
    page.goto(walk.url("/announcements/notifications/"))
    walk.shot(page, "sj-notifications")
    page.goto(walk.url("/announcements/"))
    page.get_by_role("link", name=re.compile("通し試験の連絡")).first.click()
    page.wait_for_load_state()
    expect(page.locator("main")).to_contain_text("明日の説明会の受付")
    walk.shot(page, "sj-announcement")


def sj_work(page, walk):

    walk.step("SJ：業務依頼を引き受ける")
    page.goto(walk.url("/work-requests/"))
    walk.shot(page, "sj-requests")
    page.get_by_role("link", name=re.compile("通し試験：名簿の整理")).first.click()
    page.wait_for_load_state()
    walk.shot(page, "sj-request-detail")
    page.get_by_role("button", name="引き受ける").click()
    page.wait_for_load_state()
    walk.shot(page, "sj-request-accepted")

    walk.step("SJ：シフトの希望を出す")
    page.goto(walk.url("/shifts/mine/"))
    walk.shot(page, "sj-shift-preferences")
    # 画面の幅によって表の作りが変わる（見えていない側の表にも同じ欄がある）ので、見えている欄を押す
    boxes = page.locator('main input[name="slots"]:visible')
    for i in (0, 5, 10):
        if i < boxes.count():
            boxes.nth(i).check()
    expect(page.locator('main input[name="slots"]:visible:checked')).to_have_count(min(3, boxes.count()))
    page.get_by_role("button", name="勤務希望を保存").click()
    page.wait_for_load_state()
    walk.shot(page, "sj-shift-saved")

    walk.step("SJ：日報を書く")
    page.goto(walk.url("/reports/new/"))
    page.get_by_label("出勤日").fill(datetime.date.today().isoformat())
    page.get_by_label("出勤時刻（参考）").fill("10:00")
    page.get_by_label("退勤時刻（参考）").fill("12:30")
    page.get_by_label("本日の業務内容").fill("通し試験：説明会の名簿を学部ごとに整理した。")
    page.get_by_label("引き継ぎ・お願いしたいこと（任意）").fill("残りは文学部の分です。")
    walk.shot(page, "sj-report-form")
    save = page.get_by_role("button", name="日報だけ保存")
    if not save.count():
        save = page.locator("#main, main").locator('form button[type="submit"]').last
    save.click()
    page.wait_for_load_state()
    expect(page.locator("main")).to_contain_text("説明会の名簿を学部ごとに整理した")
    walk.shot(page, "sj-report-saved")

    walk.step("SJ：頼まれた仕事を見る")
    page.goto(walk.url("/tasks/"))
    expect(page.locator("main")).to_contain_text("通し試験：名簿の整理")
    walk.shot(page, "sj-task-board")


def staff_review(page, walk):
    walk.step("職員：日報・シフト・仕事・アドレスの画面を見る")
    page.goto(walk.url("/reports/"))
    expect(page.locator("main")).to_contain_text("説明会の名簿を学部ごとに整理した")
    walk.shot(page, "staff-report-list")
    with page.expect_download() as download:
        page.locator("main").get_by_role("link", name=re.compile("Excel")).first.click()
    saved = walk.out / download.value.suggested_filename
    download.value.save_as(saved)
    if saved.stat().st_size < 2000 or not saved.read_bytes().startswith(b"PK"):
        raise AssertionError("日報の Excel が正しく作られていません。")
    print(f"  Excel：{saved.name}（{saved.stat().st_size} バイト）")
    page.goto(walk.url("/shifts/"))
    walk.shot(page, "staff-shift-month")
    page.goto(walk.url("/tasks/workload/"))
    walk.shot(page, "staff-workload")
    page.goto(walk.url("/portal-address/"))
    walk.shot(page, "staff-portal-address")
    page.goto(walk.url("/help/"))
    walk.shot(page, "staff-help")


def staff_update(page, walk, target):
    walk.step(f"職員：右上の「更新」ボタンで {target} に更新する")
    page.goto(walk.url("/accounts/manage/update/"))
    walk.shot(page, "staff-update-page-before-check")
    page.locator("main").get_by_role("button", name="今すぐ確かめる").click()
    page.wait_for_load_state()
    button = page.locator("[data-update-menu] summary")
    expect(button).to_be_visible()
    page.goto(walk.url("/reports/"))
    button.click()
    expect(page.locator(".portal-update-panel")).to_contain_text(f"新しい版 {target} があります")
    walk.shot(page, "staff-update-button-open")
    errors_before_update = len(walk.console_errors)
    page.locator(".portal-update-panel").get_by_role("button", name="今すぐ更新する").click()
    page.wait_for_load_state()
    walk.shot(page, "staff-update-started")

    deadline = time.time() + 15 * 60
    seen = set()
    while time.time() < deadline:
        time.sleep(5)
        try:
            response = page.request.get(walk.url("/accounts/manage/update/status/"), timeout=10_000)
            if response.ok:
                state = response.json()
                if state.get("state") not in seen:
                    seen.add(state.get("state"))
                    print(f"  状況：{state.get('state')} {state.get('label', '')} 版={state.get('version')}")
                if state.get("version") == target and not state.get("running"):
                    break
                if state.get("state") in {"failed", "rolled_back", "stalled"}:
                    page.goto(walk.url("/accounts/manage/update/"))
                    walk.shot(page, "staff-update-failed")
                    raise AssertionError(f"更新に失敗しました：{state}")
        except PlaywrightError:
            print("  （更新中のため、ポータルに一時的につながりません）")
    else:
        raise AssertionError("15分たっても更新が終わりませんでした。")
    # 更新の間はポータルが止まるので、開いている画面の自動の問い合わせ（通知の数など）がつながらないのは想定どおり
    walk.console_errors[errors_before_update:] = [
        line for line in walk.console_errors[errors_before_update:] if "ERR_CONNECTION_REFUSED" not in line
    ]
    page.goto(walk.url("/accounts/manage/update/"))
    expect(page.locator("body")).to_have_attribute("data-app-version", target)
    walk.shot(page, "staff-update-done")
    page.goto(walk.url("/reports/"))
    expect(page.locator("main")).to_contain_text("説明会の名簿を学部ごとに整理した")
    walk.shot(page, "staff-report-list-after-update")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", required=True)
    parser.add_argument("--staff-email", required=True)
    parser.add_argument("--staff-password", required=True)
    parser.add_argument("--out", default="walkthrough-shots")
    parser.add_argument("--update-to", help="この版への、画面のボタンでの更新も試す")
    parser.add_argument("--channel", help="使うブラウザー（例：msedge）。省略すると Playwright の Chromium")
    parser.add_argument("--sj-id", default=f"sj-walk-{int(time.time()) % 100000}")
    args = parser.parse_args()

    walk = Walk(args.base, args.out)
    first_password = "Shoki-Pass-2026!"
    new_password = "Walk-Through-2026!"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel)
        staff = browser.new_context(viewport=DESKTOP, locale="ja-JP", accept_downloads=True)
        sj = browser.new_context(viewport=PHONE, locale="ja-JP", is_mobile=True, has_touch=True, device_scale_factor=2)
        staff_page, sj_page = staff.new_page(), sj.new_page()
        walk.watch(staff_page, "職員")
        walk.watch(sj_page, "SJ")
        try:
            walk.step("職員：ログインする")
            login(staff_page, walk, args.staff_email, args.staff_password)
            walk.shot(staff_page, "staff-home")
            staff_setup(staff_page, walk, args.sj_id, first_password)
            sj_first_login(sj_page, walk, args.sj_id, first_password, new_password)
            staff_request(staff_page, walk, args.sj_id)
            sj_work(sj_page, walk)
            staff_review(staff_page, walk)
            if args.update_to:
                staff_update(staff_page, walk, args.update_to)
                walk.step("SJ：更新のあとも、変えたパスワードでログインできる")
                sj.clear_cookies()
                login(sj_page, walk, args.sj_id, new_password)
                expect(sj_page).not_to_have_url(re.compile(r"/accounts/login/"))
                walk.shot(sj_page, "sj-home-after-update")
        except Exception:
            for page, who in ((staff_page, "staff"), (sj_page, "sj")):
                try:
                    walk.shot(page, f"FAILED-{who}")
                except PlaywrightError:
                    pass
            raise
        finally:
            browser.close()
    if walk.console_errors:
        print("ブラウザーのエラー：")
        for line in walk.console_errors:
            print("  " + line)
        sys.exit(1)
    print("通しの試験：すべて期待どおりでした。")


if __name__ == "__main__":
    main()
