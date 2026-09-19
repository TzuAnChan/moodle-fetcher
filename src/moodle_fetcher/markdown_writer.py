"""store（跨機器同步的唯一真實來源）與本機 md 檔之間的轉換。

- Moodle Todo.md / Moodle Completed.md 是 store 的「本機顯示層」：每次同步都從 store
  重新渲染，所以不需要在機器之間同步這些檔案，也不會有合併衝突。
- 使用者在 md 裡做的事（打勾＝完成、在 Completed 取消打勾＝還原）會先被讀回 store，
  再重新渲染，這樣操作會跟著 store 同步到其他機器。
"""

import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from todo_sync import Store

from .config import AppConfig
from .models import Item, kind_of_id
from .storage import now_iso

log = logging.getLogger("moodle_fetcher.writer")

CATEGORY_ORDER = ["assignment", "announcement", "message"]
CATEGORY_TITLES = {
    "assignment": "作業",
    "announcement": "課程公告",
    "message": "站內訊息",
}

TODO_HEADER = (
    "# Moodle Todo\n\n"
    "<!-- 由 moodle-fetcher 自動產生：手動打勾＝完成（移到 Moodle Completed.md），其餘內容下次同步會被重新產生 -->\n"
)
COMPLETED_HEADER = (
    "# Moodle Completed\n\n"
    "<!-- 由 moodle-fetcher 自動產生：把這裡的項目取消打勾，下次同步會移回 Moodle Todo.md -->\n"
)

LINE_RE = re.compile(r"^- \[(?P<mark>[ xX])\] (?P<body>.*?) <!--id:(?P<id>\S+)-->\s*$")
_MAX_ATTEMPTS = 3


@dataclass
class RenderStatus:
    added: int = 0
    errors: dict[str, str] = field(default_factory=dict)
    session_expired: bool = False
    remote: str = "未設定"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.2)


def _write_if_changed(path: Path, text: str) -> None:
    if path.exists() and _read(path) == text:
        return
    _write_atomic(path, text)


def parse_checkboxes(text: str) -> dict[str, bool]:
    result: dict[str, bool] = {}
    for line in text.splitlines():
        m = LINE_RE.match(line.strip())
        if m:
            result[m.group("id")] = m.group("mark").lower() == "x"
    return result


def ingest_fetched(store: Store, fetched_by_kind: dict[str, list[Item]]) -> int:
    """把這次從 Moodle 抓到的內容寫進 store，回傳新增的項目數。

    只寫「來自 Moodle」的欄位；使用者狀態（status / done_at）只在項目第一次出現時
    初始化，之後絕不覆寫，否則每次抓取都會把別台機器上完成的項目重新打開。
    """
    added = 0
    for kind, items in fetched_by_kind.items():
        fetched_ids = set()
        for item in items:
            fetched_ids.add(item.item_id)
            existing = store.get(item.item_id)
            fields = item.to_fields()
            if existing is None:
                fields["status"] = "open"
                added += 1
            elif "status" not in existing:
                fields["status"] = "open"
            if kind == "assignment":
                fields["remote_open"] = True
            store.upsert(item.item_id, fields)

        if kind == "assignment":
            # 作業沒出現在這次完整抓取結果 = 已繳交或已超出設定範圍。
            # 只標記「不在 Moodle 待辦裡」而不改 status，之後如果又出現可以無損還原。
            for item_id, fields in store.items().items():
                if (
                    kind_of_id(item_id) == "assignment"
                    and fields.get("remote_open") is True
                    and item_id not in fetched_ids
                ):
                    store.upsert(item_id, {"remote_open": False})
    return added


def apply_checkboxes(store: Store, todo_text: str, completed_text: str) -> int:
    """把使用者在 md 裡的勾選動作讀回 store。回傳變更數。"""
    changed = 0
    for item_id, checked in parse_checkboxes(todo_text).items():
        if not checked:
            continue
        current = store.get(item_id)
        if current is None or current.get("status") != "done":
            store.upsert(item_id, {"status": "done", "done_at": now_iso()})
            changed += 1

    for item_id, checked in parse_checkboxes(completed_text).items():
        if checked:
            continue
        current = store.get(item_id)
        if current is not None and current.get("status") == "done":
            store.upsert(item_id, {"status": "open", "done_at": None})
            changed += 1
    return changed


def _render_line(config: AppConfig, item: Item, checked: bool) -> str:
    mark = "x" if checked else " "
    link_path = f"{config.source_vault_prefix}/{item.item_id}"

    date_prefix = ""
    if item.kind == "assignment" and item.due:
        date_prefix = f"{item.due.strftime('%Y-%m-%d %H:%M')} "

    when = ""
    if item.kind != "assignment" and item.created:
        when = f"({item.created.strftime('%m/%d')}) "

    course = f" — {item.course}" if item.course else ""
    return f"- [{mark}] {date_prefix}[[{link_path}|{when}{item.title}{course}]] <!--id:{item.item_id}-->"


def _source_file_text(item: Item) -> str:
    return (
        "---\n"
        f"type: {item.kind}\n"
        f"course: {item.course or ''}\n"
        f"due: {item.due.isoformat() if item.due else ''}\n"
        f"created: {item.created.isoformat() if item.created else ''}\n"
        f"url: {item.url}\n"
        "---\n\n"
        f"# {item.title}\n\n"
        f"{item.body_markdown}\n"
    )


def _sorted_active(kind: str, items: list[Item]) -> list[Item]:
    if kind == "assignment":
        return sorted(items, key=lambda i: (i.due is None, i.due or datetime.max, i.item_id))
    return sorted(items, key=lambda i: (i.created or datetime.min, i.item_id), reverse=True)


def _render(config: AppConfig, store: Store, status: RenderStatus, completed_count: int) -> tuple[str, str]:
    all_fields = store.items()

    active: dict[str, list[Item]] = {k: [] for k in CATEGORY_ORDER}
    done: list[tuple[str, Item]] = []
    for item_id, fields in all_fields.items():
        kind = fields.get("kind") or kind_of_id(item_id)
        if kind not in active:
            continue
        if fields.get("status") == "done":
            done.append((fields.get("done_at") or "", Item.from_fields(item_id, fields)))
            continue
        if "title" not in fields:
            continue  # 只有殘留的空殼（別台機器歸檔、這台還沒抓過），沒有可顯示的內容
        if kind == "assignment" and fields.get("remote_open") is False:
            continue
        active[kind].append(Item.from_fields(item_id, fields))

    enabled = {
        "assignment": config.fetch_assignments,
        "announcement": config.fetch_announcements,
        "message": config.fetch_messages,
    }

    parts = [TODO_HEADER]
    if status.session_expired:
        parts.append(
            f"\n> ⚠️ Moodle session 已過期（{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}）。"
            "請執行 `python -m moodle_fetcher login` 重新登入。\n"
        )
    for kind in CATEGORY_ORDER:
        if not enabled[kind] and not active[kind]:
            continue
        parts.append(f"\n## {CATEGORY_TITLES[kind]}\n")
        items = _sorted_active(kind, active[kind])
        parts.append("\n".join(_render_line(config, i, False) for i in items) + "\n" if items else "*（無）*\n")

    if status.session_expired:
        sync_state = "Session 過期"
    elif "network" in status.errors:
        sync_state = "Moodle 無法連線（沒網路？顯示的是本機資料）"
    elif status.errors:
        sync_state = f"部分失敗 ({', '.join(status.errors)})"
    else:
        sync_state = "OK"
    parts.append(
        "\n<!--[MoodleFetcher Status]\n"
        f"Last sync: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Status: {sync_state} | "
        f"新增: {status.added} | 完成: {completed_count} | 遠端: {status.remote} | "
        f"待同步: {store.pending_count()} | 裝置: {store.device_id}\n"
        "-->\n"
    )

    done.sort(key=lambda pair: (pair[0], pair[1].item_id), reverse=True)
    completed_lines = "\n".join(_render_line(config, item, True) for _, item in done)
    completed_text = COMPLETED_HEADER + ("\n" + completed_lines + "\n" if completed_lines else "")

    return "".join(parts), completed_text


def _write_source_files(config: AppConfig, store: Store) -> None:
    source_dir = Path(config.source_dir)
    source_dir.mkdir(parents=True, exist_ok=True)
    for item_id, fields in store.items().items():
        if "title" not in fields:
            continue
        item = Item.from_fields(item_id, fields)
        _write_if_changed(source_dir / f"{item_id}.md", _source_file_text(item))


def render_files(config: AppConfig, store: Store, status: RenderStatus) -> dict[str, int]:
    """讀 md 裡的勾選 → 寫回 store → 重新渲染兩個 md。

    寫檔前會確認 md 在這段期間沒有被使用者（Obsidian）改過；改過就整個重來，
    避免覆蓋掉使用者剛打的勾。
    """
    todo_path = Path(config.todo_file)
    completed_path = Path(config.completed_file)
    completed_count = 0

    for attempt in range(_MAX_ATTEMPTS):
        todo_before = _read(todo_path)
        completed_before = _read(completed_path)
        completed_count += apply_checkboxes(store, todo_before, completed_before)

        todo_text, completed_text = _render(config, store, status, completed_count)
        _write_source_files(config, store)

        if _read(todo_path) == todo_before and _read(completed_path) == completed_before:
            _write_atomic(todo_path, todo_text)
            _write_if_changed(completed_path, completed_text)
            break
    else:
        # 連續幾次都撞上使用者正在編輯：這次不寫，寧可留著舊內容，下次同步再處理
        log.warning("Todo/Completed 檔案一直在被修改，這次先不覆寫")

    return {"completed": completed_count}
