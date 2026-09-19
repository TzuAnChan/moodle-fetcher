import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from playwright.sync_api import BrowserContext, Error as PlaywrightError, Page, sync_playwright

from .config import AppConfig

LOCK_STALE_SECONDS = 300  # 超過這麼久沒釋放的鎖視為上次沒清乾淨，自動搶回來


class SessionExpiredError(Exception):
    pass


class AlreadyRunningError(Exception):
    pass


class MoodleUnreachableError(Exception):
    """連不上 Moodle（沒網路、學校網站掛了）。跟 session 過期是兩回事，不需要重新登入。"""


@contextmanager
def _profile_lock(profile_dir: Path):
    """同一份 browser-profile 同時只能被一個 process 用，不然會撞出假的
    session 過期（兩邊搶讀寫同一份 cookie 狀態，其中一個讀到不完整的結果）。
    """
    lock_path = profile_dir / ".moodle-fetcher.lock"

    if lock_path.exists():
        age = time.time() - lock_path.stat().st_mtime
        if age > LOCK_STALE_SECONDS:
            lock_path.unlink(missing_ok=True)  # 上次大概沒正常結束，搶回來

    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except FileExistsError:
        raise AlreadyRunningError(
            "已經有另一個 moodle-fetcher 在用同一份瀏覽器 session，這次先跳過，避免搶用造成誤判成 session 過期。"
        )

    try:
        yield
    finally:
        lock_path.unlink(missing_ok=True)


@dataclass
class MoodleSession:
    context: BrowserContext
    page: Page
    sesskey: str
    userid: int
    config: AppConfig


def _is_login_redirect(url: str, config: AppConfig) -> bool:
    return (config.moodle_url_stripped not in url) or ("/login/" in url)


@contextmanager
def moodle_session(config: AppConfig, headless: bool = True):
    """開一個沿用已儲存 SSO session 的瀏覽器 context。

    若 session 已過期（被導回登入頁），拋出 SessionExpiredError，
    呼叫端應該提示使用者執行互動式登入。
    """
    profile_dir = Path(config.browser_profile_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)

    with _profile_lock(profile_dir):
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                str(profile_dir), headless=headless
            )
            try:
                page = context.new_page()
                try:
                    page.goto(f"{config.moodle_url_stripped}/my/", wait_until="networkidle")
                except PlaywrightError as e:
                    raise MoodleUnreachableError(str(e).splitlines()[0]) from e
                if _is_login_redirect(page.url, config):
                    raise SessionExpiredError(
                        "Moodle session 已過期或尚未登入，"
                        "請執行「python -m moodle_fetcher login」重新登入。"
                    )
                sesskey = page.evaluate("() => M.cfg.sesskey")
                userid = page.evaluate("() => M.cfg.userId")
                yield MoodleSession(
                    context=context, page=page, sesskey=sesskey, userid=userid, config=config
                )
            finally:
                context.close()


def login_interactive(config: AppConfig, timeout_seconds: int = 600) -> None:
    """跳出可見瀏覽器視窗，讓使用者手動走完 SSO 登入，之後把 session 存進本機 profile。"""
    profile_dir = Path(config.browser_profile_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)

    with _profile_lock(profile_dir):
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(str(profile_dir), headless=False)
            page = context.new_page()
            page.goto(f"{config.moodle_url_stripped}/my/")
            print("請在跳出的瀏覽器視窗完成登入（含 SSO／兩階段驗證），完成後這裡會自動偵測。")

            deadline = time.time() + timeout_seconds
            logged_in = False
            while time.time() < deadline:
                if not _is_login_redirect(page.url, config):
                    logged_in = True
                    break
                time.sleep(2)

            if logged_in:
                print("偵測到登入成功，session 已儲存。之後可以用 headless 模式背景同步。")
            else:
                print(f"等待超過 {timeout_seconds} 秒仍未偵測到登入完成，請重新執行 login 再試一次。")

            context.close()
