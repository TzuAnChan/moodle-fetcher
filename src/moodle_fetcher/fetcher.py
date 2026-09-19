import logging

from . import moodle_api
from .ajax_client import MoodleAjaxError
from playwright.sync_api import Error as PlaywrightError

from .auth import AlreadyRunningError, MoodleUnreachableError, SessionExpiredError, moodle_session
from .config import AppConfig
from .markdown_writer import RenderStatus, ingest_fetched, render_files
from .storage import open_store

log = logging.getLogger("moodle_fetcher.fetcher")


def _remote_label(config: AppConfig, result) -> str:
    if not config.sync_url:
        return "未設定"
    return "OK" if result.ok else f"失敗（{result.error}）"


def _fetch_all(config: AppConfig, status: RenderStatus, fetched: dict[str, list]) -> None:
    with moodle_session(config, headless=True) as session:
        courses = moodle_api.get_enrolled_courses(session)

        if config.fetch_assignments:
            try:
                fetched["assignment"] = moodle_api.fetch_assignments(
                    session, config.assignment_lookahead_days, config.assignment_overdue_lookback_days
                )
            except MoodleAjaxError as e:
                log.error("抓作業失敗: %s", e)
                status.errors["assignment"] = str(e)

        if config.fetch_announcements:
            try:
                fetched["announcement"] = moodle_api.fetch_announcements(
                    session, courses, config.announcement_lookback_days
                )
            except MoodleAjaxError as e:
                log.error("抓公告失敗: %s", e)
                status.errors["announcement"] = str(e)

        if config.fetch_messages:
            try:
                fetched["message"] = moodle_api.fetch_messages(session, config.message_lookback_days)
            except MoodleAjaxError as e:
                log.error("抓站內訊息失敗: %s", e)
                status.errors["message"] = str(e)


def run_sync(config: AppConfig) -> None:
    store = open_store(config)
    status = RenderStatus()
    try:
        # 先拉別台機器的變動（例如它們歸檔的項目），再抓 Moodle、再渲染
        first = store.sync()
        if not first.ok:
            log.warning("遠端同步失敗，先用本地資料繼續：%s", first.error)

        # 傳進去讓它就地填：中途斷線時，已經抓到的類別還是保留
        fetched: dict[str, list] = {}
        try:
            _fetch_all(config, status, fetched)
        except AlreadyRunningError as e:
            log.info(str(e))
            return
        except SessionExpiredError as e:
            log.warning(str(e))
            status.session_expired = True
        except (MoodleUnreachableError, PlaywrightError) as e:
            reason = str(e).splitlines()[0] if str(e) else type(e).__name__
            log.warning("連不上 Moodle，這次只用本機資料渲染：%s", reason)
            status.errors["network"] = reason

        status.added = ingest_fetched(store, fetched)
        synced = store.sync()
        status.remote = _remote_label(config, synced)

        stats = render_files(config, store, status)

        # 渲染時讀到的勾選動作也要推上去
        if stats["completed"] and store.pending_count():
            synced = store.sync()
            status.remote = _remote_label(config, synced)

        log.info(
            "同步完成：新增 %d 筆，完成/還原 %d 筆，遠端 %s，待同步 %d",
            status.added, stats["completed"], status.remote, store.pending_count(),
        )
    finally:
        store.close()
