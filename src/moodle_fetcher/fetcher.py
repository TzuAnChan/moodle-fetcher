import logging

from . import moodle_api
from .ajax_client import MoodleAjaxError
from .auth import AlreadyRunningError, SessionExpiredError, moodle_session
from .config import AppConfig
from .markdown_writer import sync_todo_file, write_session_expired_warning
from .state import StateStore

log = logging.getLogger("moodle_fetcher.fetcher")


def run_sync(config: AppConfig) -> None:
    state = StateStore(config.db_path)

    try:
        with moodle_session(config, headless=True) as session:
            courses = moodle_api.get_enrolled_courses(session)

            fetched_by_kind: dict[str, list] = {}
            errors: dict[str, str] = {}

            if config.fetch_assignments:
                try:
                    fetched_by_kind["assignment"] = moodle_api.fetch_assignments(
                        session, config.assignment_lookahead_days, config.assignment_overdue_lookback_days
                    )
                except MoodleAjaxError as e:
                    log.error("抓作業失敗: %s", e)
                    errors["assignment"] = str(e)

            if config.fetch_announcements:
                try:
                    fetched_by_kind["announcement"] = moodle_api.fetch_announcements(
                        session, courses, config.announcement_lookback_days
                    )
                except MoodleAjaxError as e:
                    log.error("抓公告失敗: %s", e)
                    errors["announcement"] = str(e)

            if config.fetch_messages:
                try:
                    fetched_by_kind["message"] = moodle_api.fetch_messages(
                        session, config.message_lookback_days
                    )
                except MoodleAjaxError as e:
                    log.error("抓站內訊息失敗: %s", e)
                    errors["message"] = str(e)

    except AlreadyRunningError as e:
        log.info(str(e))
        return
    except SessionExpiredError as e:
        log.warning(str(e))
        write_session_expired_warning(config)
        return

    stats = sync_todo_file(config, state, fetched_by_kind, errors)
    state.save()
    log.info("同步完成：新增 %d 筆，歸檔 %d 筆", stats["added"], stats["archived"])
