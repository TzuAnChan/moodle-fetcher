"""跟 Moodle 拿資料的兩條路：

1. 內部 AJAX 服務（/lib/ajax/service.php）：只有 Moodle 自己前端 JS 有在用的
   external function 才會開放（有標 `ajax => true`）。已經在這個學校的 Moodle
   上實測可用的：core_course_get_enrolled_courses_by_timeline_classification、
   core_calendar_get_action_events_by_timesort、core_message_get_conversations。
   mod_assign_get_assignments、mod_forum_get_forums_by_courses 這些「只給官方
   App 用」的 function 在這裡會回 servicenotavailable。

2. 一般網頁 HTML（Playwright 直接開頁面讀 DOM）：公告討論區沒有對應的 ajax
   function，只能用這條路。選用的 CSS selector 是照這個學校目前的 Moodle
   （Moove 主題）實測出來的，之後校方升級版面有可能會失效，要跟著調整。

欄位可能因為 Moodle 版本不同而有出入，每個類別都包了 try/except，單一類別壞掉
不會讓整次同步失敗。用 `python -m moodle_fetcher debug <methodname>` 可以印出
某個 ajax method 的原始回傳內容來對照。
"""

import logging
import re
from datetime import datetime, timedelta

from . import ajax_client
from .auth import MoodleSession
from .html_util import html_to_markdown
from .models import Item

log = logging.getLogger("moodle_fetcher.api")

ANNOUNCEMENT_NAME_RE = re.compile(r"公告|announce|news", re.IGNORECASE)


def _ts(unix_ts: int | float | None) -> datetime | None:
    if not unix_ts:
        return None
    return datetime.fromtimestamp(unix_ts)


def get_enrolled_courses(session: MoodleSession) -> list[dict]:
    """只拿目前這學期還在進行中的課程，避免公告/作業被歷年舊課程洗版。"""
    data = ajax_client.call(
        session,
        "core_course_get_enrolled_courses_by_timeline_classification",
        {"classification": "inprogress", "limit": 0, "offset": 0},
    )
    return data.get("courses", [])


def fetch_assignments(session: MoodleSession, lookahead_days: int, overdue_lookback_days: int) -> list[Item]:
    """用 core_calendar_get_action_events_by_timesort（Dashboard Timeline 用的
    同一支 function）取代 mod_assign_get_assignments —— 後者沒有開放 ajax。
    """
    now = datetime.now()
    timesortfrom = int((now - timedelta(days=overdue_lookback_days)).timestamp())
    timesortto = int((now + timedelta(days=lookahead_days)).timestamp())

    data = ajax_client.call(
        session,
        "core_calendar_get_action_events_by_timesort",
        {"timesortfrom": timesortfrom, "timesortto": timesortto, "limitnum": 50},
    )

    items: list[Item] = []
    for event in data.get("events", []):
        if event.get("component") != "mod_assign":
            continue

        action = event.get("action") or {}
        if action.get("actionable") is False:
            continue  # 已經不需要再處理（通常代表已繳交）

        due = _ts(event.get("timesort"))
        url = event.get("url") or action.get("url") or ""
        course_name = (event.get("course") or {}).get("fullname")

        body = (
            f"- 課程：{course_name or ''}\n"
            f"- 截止時間：{due.strftime('%Y-%m-%d %H:%M') if due else '未知'}\n"
            f"- 連結：{url}\n\n---\n\n"
            + html_to_markdown(event.get("description"))
        )
        items.append(
            Item(
                kind="assignment",
                item_id=f"assignment-{event['id']}",
                title=event.get("activityname") or event.get("name", "(未命名作業)"),
                course=course_name,
                due=due,
                url=url,
                body_markdown=body,
            )
        )
    return items


def _find_announcement_forum_ids(session: MoodleSession, courseid: int) -> list[int]:
    page = session.page
    page.goto(
        f"{session.config.moodle_url_stripped}/mod/forum/index.php?id={courseid}",
        wait_until="networkidle",
    )
    links = page.eval_on_selector_all(
        'a[href*="/mod/forum/view.php?id="]',
        "els => els.map(e => ({t: e.textContent.trim(), h: e.href}))",
    )
    forum_ids = []
    for link in links:
        if ANNOUNCEMENT_NAME_RE.search(link["t"]):
            m = re.search(r"id=(\d+)", link["h"])
            if m:
                forum_ids.append(int(m.group(1)))
    return forum_ids


def _list_discussion_ids(session: MoodleSession, forum_cmid: int) -> list[int]:
    page = session.page
    page.goto(
        f"{session.config.moodle_url_stripped}/mod/forum/view.php?id={forum_cmid}",
        wait_until="networkidle",
    )
    links = page.eval_on_selector_all(
        'a[href*="/mod/forum/discuss.php?d="]',
        "els => els.map(e => e.href)",
    )
    ids = set()
    for href in links:
        m = re.match(r".*discuss\.php\?d=(\d+)$", href)
        if m:
            ids.add(int(m.group(1)))
    return sorted(ids)


def _scrape_discussion(session: MoodleSession, discussion_id: int) -> dict | None:
    page = session.page
    page.goto(
        f"{session.config.moodle_url_stripped}/mod/forum/discuss.php?d={discussion_id}",
        wait_until="networkidle",
    )
    first_post = page.query_selector(".forumpost.firstpost")
    if not first_post:
        return None

    subject_el = first_post.query_selector('[data-region-content="forum-post-core-subject"]')
    author_el = first_post.query_selector('a[href*="/user/view.php"]')
    time_el = first_post.query_selector("time[datetime]")
    content_el = first_post.query_selector(".post-content-container")

    created = None
    if time_el:
        raw = time_el.get_attribute("datetime")
        if raw:
            try:
                created = datetime.fromisoformat(raw)
            except ValueError:
                created = None

    # 有些論壇（例如全站公告）會被 Moodle 塞進「每一門課」的討論區列表裡，
    # 不能相信是從哪堂課的頁面爬到的，body class 裡的 course-<id> 才是真正歸屬的課程
    body_class = page.eval_on_selector("body", "el => el.className") or ""
    m = re.search(r"\bcourse-(\d+)\b", body_class)
    real_courseid = int(m.group(1)) if m else None

    return {
        "title": subject_el.inner_text().strip() if subject_el else "(無標題公告)",
        "courseid": real_courseid,
        "author": author_el.inner_text().strip() if author_el else "",
        "created": created,
        "body_html": content_el.inner_html() if content_el else "",
    }


def fetch_announcements(session: MoodleSession, courses: list[dict], lookback_days: int) -> list[Item]:
    """公告討論區沒有開放 ajax function，改用 Playwright 直接讀 HTML。"""
    items: list[Item] = []
    cutoff = datetime.now(tz=None) - timedelta(days=lookback_days)
    seen_forum_ids: set[int] = set()
    course_name_by_id = {c["id"]: c.get("fullname") for c in courses}

    for course in courses:
        courseid = course["id"]
        try:
            forum_ids = _find_announcement_forum_ids(session, courseid)
        except Exception as e:
            log.warning("找課程 %s 的公告討論區失敗: %s", courseid, e)
            continue

        for forum_id in forum_ids:
            if forum_id in seen_forum_ids:
                continue
            seen_forum_ids.add(forum_id)

            try:
                discussion_ids = _list_discussion_ids(session, forum_id)
            except Exception as e:
                log.warning("列出討論區 %s 的文章失敗: %s", forum_id, e)
                continue

            for discussion_id in discussion_ids:
                try:
                    detail = _scrape_discussion(session, discussion_id)
                except Exception as e:
                    log.warning("抓公告 %s 內容失敗: %s", discussion_id, e)
                    continue
                if not detail:
                    continue

                created = detail["created"]
                if created and created.replace(tzinfo=None) < cutoff:
                    continue

                real_courseid = detail.get("courseid")
                if real_courseid == 1:
                    course_name = "全站公告"
                elif real_courseid in course_name_by_id:
                    course_name = course_name_by_id[real_courseid]
                else:
                    course_name = course_name_by_id.get(courseid)  # 抓不到就退回原本猜的課程

                url = f"{session.config.moodle_url_stripped}/mod/forum/discuss.php?d={discussion_id}"
                body = (
                    f"- 課程：{course_name or ''}\n"
                    f"- 發佈者：{detail['author']}\n"
                    f"- 時間：{created.strftime('%Y-%m-%d %H:%M') if created else '未知'}\n"
                    f"- 連結：{url}\n\n---\n\n"
                    + html_to_markdown(detail["body_html"])
                )
                items.append(
                    Item(
                        kind="announcement",
                        item_id=f"announcement-{discussion_id}",
                        title=detail["title"],
                        course=course_name,
                        created=created.replace(tzinfo=None) if created else None,
                        url=url,
                        body_markdown=body,
                        extra={"author": detail["author"]},
                    )
                )
    return items


def fetch_messages(session: MoodleSession, lookback_days: int) -> list[Item]:
    items: list[Item] = []
    cutoff = datetime.now() - timedelta(days=lookback_days)

    try:
        data = ajax_client.call(
            session,
            "core_message_get_conversations",
            {"userid": session.userid, "limitfrom": 0, "limitnum": 50},
        )
    except ajax_client.MoodleAjaxError as e:
        log.warning("抓 Moodle 站內訊息失敗，略過這個類別: %s", e)
        return items

    for conv in data.get("conversations", []):
        messages = conv.get("messages") or []
        if not messages:
            continue
        last = messages[-1]

        created = _ts(last.get("timecreated"))
        if created and created < cutoff:
            continue

        sender = conv.get("name") or _other_member_name(session, conv) or "(未命名對話)"
        message_id = last.get("id", conv["id"])
        url = f"{session.config.moodle_url_stripped}/message/index.php?id={conv['id']}"

        preview_text = html_to_markdown(last.get("text"))
        body = (
            f"- 來自：{sender}\n"
            f"- 時間：{created.strftime('%Y-%m-%d %H:%M') if created else '未知'}\n"
            f"- 連結：{url}\n\n---\n\n"
            + preview_text
        )
        items.append(
            Item(
                kind="message",
                item_id=f"message-{conv['id']}-{message_id}",
                title=f"{sender}：{preview_text[:30]}",
                created=created,
                url=url,
                body_markdown=body,
                extra={"conversation_id": conv["id"]},
            )
        )
    return items


def _other_member_name(session: MoodleSession, conv: dict) -> str | None:
    for member in conv.get("members") or []:
        if member.get("id") != session.userid:
            return member.get("fullname")
    return None
