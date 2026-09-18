from datetime import datetime

import pytest

from moodle_fetcher.config import AppConfig
from moodle_fetcher.markdown_writer import sync_todo_file
from moodle_fetcher.models import Item
from moodle_fetcher.state import StateStore


@pytest.fixture
def config(tmp_path):
    return AppConfig(
        moodle_url="https://moodle2.ntust.edu.tw",
        todo_file=str(tmp_path / "Moodle Todo.md"),
        source_dir=str(tmp_path / "Moodle Source"),
        source_vault_prefix="Tool/Moodle Source",
        db_path=str(tmp_path / "state.json"),
    )


@pytest.fixture
def state(config):
    return StateStore(config.db_path)


def _assignment(id_suffix="1", due=datetime(2026, 9, 25, 23, 59), title="HW1"):
    return Item(
        kind="assignment",
        item_id=f"assignment-{id_suffix}",
        title=title,
        course="OOP",
        due=due,
        url="https://moodle2.ntust.edu.tw/mod/assign/view.php?id=1",
        body_markdown="內容",
    )


def _announcement(id_suffix="1", created=datetime(2026, 9, 16, 10, 0), title="公告A"):
    return Item(
        kind="announcement",
        item_id=f"announcement-{id_suffix}",
        title=title,
        course="OOP",
        created=created,
        url="https://moodle2.ntust.edu.tw/mod/forum/discuss.php?d=1",
        body_markdown="內容",
    )


def test_new_assignment_written_and_source_file_created(config, state):
    stats = sync_todo_file(config, state, {"assignment": [_assignment()]}, {})

    assert stats["added"] == 1
    text = open(config.todo_file, encoding="utf-8").read()
    assert "assignment-1" in text
    assert "2026-09-25 23:59" in text
    assert "HW1" in text

    source_file = f"{config.source_dir}/assignment-1.md"
    import os
    assert os.path.exists(source_file)


def test_rerun_does_not_duplicate(config, state):
    sync_todo_file(config, state, {"assignment": [_assignment()]}, {})
    stats = sync_todo_file(config, state, {"assignment": [_assignment()]}, {})

    assert stats["added"] == 0
    text = open(config.todo_file, encoding="utf-8").read()
    assert text.count("<!--id:assignment-1-->") == 1


def test_checked_item_is_archived_and_removed(config, state):
    sync_todo_file(config, state, {"assignment": [_assignment()]}, {})

    # 模擬使用者在檔案裡打勾
    path = config.todo_file
    text = open(path, encoding="utf-8").read()
    text = text.replace("- [ ]", "- [x]", 1)
    open(path, "w", encoding="utf-8").write(text)

    stats = sync_todo_file(config, state, {"assignment": [_assignment()]}, {})

    assert stats["archived"] == 1
    text = open(path, encoding="utf-8").read()
    assert "assignment-1" not in text
    assert state.is_archived("assignment-1")

    completed_path = path.replace("Moodle Todo.md", "Moodle Completed.md")
    completed_text = open(completed_path, encoding="utf-8").read()
    assert "assignment-1" in completed_text


def test_archived_item_not_resurrected_even_if_still_fetched(config, state):
    sync_todo_file(config, state, {"assignment": [_assignment()]}, {})
    path = config.todo_file
    text = open(path, encoding="utf-8").read().replace("- [ ]", "- [x]", 1)
    open(path, "w", encoding="utf-8").write(text)
    sync_todo_file(config, state, {"assignment": [_assignment()]}, {})

    # 作業還是同一筆（remote 還回傳一樣的 due date），但已被使用者勾完歸檔過
    stats = sync_todo_file(config, state, {"assignment": [_assignment()]}, {})
    assert stats["added"] == 0
    text = open(path, encoding="utf-8").read()
    assert "assignment-1" not in text


def test_assignment_disappearing_from_fetch_is_removed(config, state):
    sync_todo_file(config, state, {"assignment": [_assignment()]}, {})
    # 第二次同步：這筆作業已經繳交，mod_assign fetch 不會再回傳它
    stats = sync_todo_file(config, state, {"assignment": []}, {})

    text = open(config.todo_file, encoding="utf-8").read()
    assert "assignment-1" not in text


def test_announcement_persists_even_if_not_in_next_fetch_window(config, state):
    sync_todo_file(config, state, {"announcement": [_announcement()]}, {})
    # 第二次同步：這則公告已經滑出 lookback window，fetch 結果沒有它
    stats = sync_todo_file(config, state, {"announcement": []}, {})

    text = open(config.todo_file, encoding="utf-8").read()
    assert "announcement-1" in text


def test_assignment_due_date_refresh(config, state):
    sync_todo_file(config, state, {"assignment": [_assignment(due=datetime(2026, 9, 25, 23, 59))]}, {})
    sync_todo_file(config, state, {"assignment": [_assignment(due=datetime(2026, 10, 1, 23, 59))]}, {})

    text = open(config.todo_file, encoding="utf-8").read()
    assert "2026-10-01 23:59" in text
    assert "2026-09-25 23:59" not in text


def test_multiple_categories_rendered_with_headings(config, state):
    sync_todo_file(
        config, state,
        {"assignment": [_assignment()], "announcement": [_announcement()]},
        {},
    )
    text = open(config.todo_file, encoding="utf-8").read()
    assert "## 作業" in text
    assert "## 課程公告" in text
