import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .config import AppConfig
from .models import Item
from .state import StateStore

CATEGORY_ORDER = ["assignment", "announcement", "message"]
CATEGORY_TITLES = {
    "assignment": "作業",
    "announcement": "課程公告",
    "message": "站內訊息",
}

HEADER = (
    "# Moodle Todo\n\n"
    "<!-- 由 moodle-fetcher 自動維護：手動打勾即可完成／歸檔，其餘結構請勿手動更動 -->\n"
)

LINE_RE = re.compile(r"^- \[(?P<mark>[ xX])\] (?P<body>.*?) <!--id:(?P<id>\S+)-->\s*$")
SESSION_WARNING_RE = re.compile(r"^> ⚠️ .*$\n?", re.MULTILINE)


@dataclass
class ExistingLine:
    checked: bool
    raw_line: str
    kind: str


def _id_to_kind(item_id: str) -> str:
    return item_id.split("-", 1)[0]


def _parse_existing(todo_path: Path) -> dict[str, ExistingLine]:
    if not todo_path.exists():
        return {}

    existing: dict[str, ExistingLine] = {}
    for line in todo_path.read_text(encoding="utf-8").splitlines():
        m = LINE_RE.match(line.strip())
        if not m:
            continue
        item_id = m.group("id")
        existing[item_id] = ExistingLine(
            checked=m.group("mark").lower() == "x",
            raw_line=line.strip(),
            kind=_id_to_kind(item_id),
        )
    return existing


def _write_source_file(config: AppConfig, item: Item) -> None:
    source_dir = Path(config.source_dir)
    source_dir.mkdir(parents=True, exist_ok=True)
    path = source_dir / f"{item.item_id}.md"

    frontmatter = (
        "---\n"
        f"type: {item.kind}\n"
        f"course: {item.course or ''}\n"
        f"due: {item.due.isoformat() if item.due else ''}\n"
        f"created: {item.created.isoformat() if item.created else ''}\n"
        f"url: {item.url}\n"
        "---\n\n"
    )
    path.write_text(frontmatter + f"# {item.title}\n\n" + item.body_markdown + "\n", encoding="utf-8")


def _render_line(config: AppConfig, item: Item, checked: bool) -> str:
    mark = "x" if checked else " "
    link_path = f"{config.source_vault_prefix}/{item.item_id}"

    if item.kind == "assignment" and item.due:
        date_prefix = f"{item.due.strftime('%Y-%m-%d %H:%M')} "
    else:
        date_prefix = ""

    when = ""
    if item.kind != "assignment" and item.created:
        when = f"({item.created.strftime('%m/%d')}) "

    course = f" — {item.course}" if item.course else ""
    alias = f"{when}{item.title}{course}"
    return f"- [{mark}] {date_prefix}[[{link_path}|{alias}]] <!--id:{item.item_id}-->"


def sync_todo_file(
    config: AppConfig,
    state: StateStore,
    fetched_by_kind: dict[str, list[Item]],
    errors: dict[str, str],
) -> dict[str, int]:
    """把這次抓到的 Item 跟現有 Todo.md 合併寫回。回傳統計數字給呼叫端印 log。"""

    todo_path = Path(config.todo_file)
    completed_path = todo_path.with_name(todo_path.stem.replace("Todo", "Completed") + todo_path.suffix)

    existing = _parse_existing(todo_path)

    newly_completed: list[str] = []
    added_count = 0

    sections: dict[str, list[str]] = {k: [] for k in CATEGORY_ORDER}

    for kind in CATEGORY_ORDER:
        fetched_items = {item.item_id: item for item in fetched_by_kind.get(kind, [])}

        # 1) 現有仍在檔案裡、且這次類別有抓的項目：勾選的歸檔，未勾的用新資料刷新
        seen_ids: set[str] = set()
        for item_id, existing_line in list(existing.items()):
            if existing_line.kind != kind:
                continue
            seen_ids.add(item_id)

            if existing_line.checked:
                newly_completed.append(existing_line.raw_line)
                state.archive(item_id)
                continue

            if item_id in fetched_items:
                sections[kind].append(_render_line(config, fetched_items[item_id], checked=False))
            elif kind == "assignment":
                # 作業不在這次抓到的清單裡 = 已送出或超出設定範圍，直接移除
                continue
            else:
                # 公告/訊息維持原樣（避免每次重排、也不會因視窗滑動而消失）
                sections[kind].append(existing_line.raw_line)

        # 2) 全新項目
        for item_id, item in fetched_items.items():
            if item_id in seen_ids or state.is_archived(item_id):
                continue
            _write_source_file(config, item)
            sections[kind].append(_render_line(config, item, checked=False))
            added_count += 1

    body_parts = [HEADER]
    for kind in CATEGORY_ORDER:
        if not sections[kind] and kind not in fetched_by_kind and kind not in {
            _id_to_kind(i) for i in existing
        }:
            continue
        body_parts.append(f"\n## {CATEGORY_TITLES[kind]}\n")
        if sections[kind]:
            body_parts.append("\n".join(sections[kind]) + "\n")
        else:
            body_parts.append("*（無）*\n")

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    status = "OK" if not errors else f"部分失敗 ({', '.join(errors)})"
    body_parts.append(
        "\n<!--[MoodleFetcher Status]\n"
        f"Last sync: {now} | Status: {status} | 新增: {added_count} | 歸檔: {len(newly_completed)}\n"
        "-->\n"
    )

    todo_path.parent.mkdir(parents=True, exist_ok=True)
    todo_path.write_text("".join(body_parts), encoding="utf-8")

    if newly_completed:
        with open(completed_path, "a", encoding="utf-8") as f:
            for line in newly_completed:
                f.write(line + "\n")

    return {"added": added_count, "archived": len(newly_completed)}


def write_session_expired_warning(config: AppConfig) -> None:
    todo_path = Path(config.todo_file)
    todo_path.parent.mkdir(parents=True, exist_ok=True)

    existing_text = todo_path.read_text(encoding="utf-8") if todo_path.exists() else HEADER
    existing_text = SESSION_WARNING_RE.sub("", existing_text)

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    warning = f"> ⚠️ Moodle session 已過期（{now}）。請執行 `python -m moodle_fetcher login` 重新登入。\n\n"

    if existing_text.startswith("# Moodle Todo"):
        head, _, rest = existing_text.partition("\n\n")
        new_text = head + "\n\n" + warning + rest
    else:
        new_text = HEADER + "\n" + warning + existing_text

    todo_path.write_text(new_text, encoding="utf-8")
