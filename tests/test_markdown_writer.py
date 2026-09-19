import json
from datetime import datetime
from pathlib import Path

import pytest
from todo_sync import MemoryRemote, Store

from moodle_fetcher.config import AppConfig
from moodle_fetcher.markdown_writer import RenderStatus, ingest_fetched, render_files
from moodle_fetcher.models import Item
from moodle_fetcher.storage import _migrate_legacy_state


def make_config(root: Path, name: str = "m") -> AppConfig:
    machine = root / name
    return AppConfig(
        moodle_url="https://moodle2.ntust.edu.tw",
        todo_file=str(machine / "Moodle Todo.md"),
        source_dir=str(machine / "Moodle Source"),
        source_vault_prefix="Tool/Moodle Source",
        store_path=str(machine / "store.db"),
    )


class Machine:
    """模擬一台跑 moodle-fetcher 的機器：自己的 md 檔和 store，共用同一個遠端。"""

    def __init__(self, root: Path, name: str, remote: MemoryRemote | None = None):
        self.config = make_config(root, name)
        self.store = Store(self.config.store_path, remote=remote, device_id=name)

    def sync(self, fetched=None, **status_kwargs) -> RenderStatus:
        status = RenderStatus(**status_kwargs)
        self.store.sync()
        status.added = ingest_fetched(self.store, fetched or {})
        self.store.sync()
        render_files(self.config, self.store, status)
        self.store.sync()
        return status

    @property
    def todo(self) -> str:
        return Path(self.config.todo_file).read_text(encoding="utf-8")

    @property
    def completed(self) -> str:
        return Path(self.config.completed_file).read_text(encoding="utf-8")

    def edit_todo(self, old: str, new: str) -> None:
        path = Path(self.config.todo_file)
        text = path.read_text(encoding="utf-8")
        assert old in text
        path.write_text(text.replace(old, new, 1), encoding="utf-8")


def assignment(n="1", due=datetime(2026, 9, 25, 23, 59), title="HW1"):
    return Item(
        kind="assignment", item_id=f"assignment-{n}", title=title, course="OOP",
        due=due, url="https://moodle2.ntust.edu.tw/mod/assign/view.php?id=1", body_markdown="內容",
    )


def announcement(n="1", created=datetime(2026, 9, 16, 10, 0), title="公告A"):
    return Item(
        kind="announcement", item_id=f"announcement-{n}", title=title, course="OOP",
        created=created, url="https://moodle2.ntust.edu.tw/mod/forum/discuss.php?d=1",
        body_markdown="內容",
    )


@pytest.fixture
def m(tmp_path):
    return Machine(tmp_path, "a")


def test_new_assignment_is_rendered_with_source_file(m):
    status = m.sync({"assignment": [assignment()]})
    assert status.added == 1
    assert "2026-09-25 23:59" in m.todo and "HW1" in m.todo
    assert (Path(m.config.source_dir) / "assignment-1.md").exists()


def test_rerun_does_not_duplicate_or_regenerate(m):
    m.sync({"assignment": [assignment()]})
    pending_before = m.store.pending_count()
    status = m.sync({"assignment": [assignment()]})
    assert status.added == 0
    assert m.todo.count("<!--id:assignment-1-->") == 1
    assert m.store.pending_count() == pending_before


def test_checking_a_box_moves_item_to_completed_and_keeps_it_gone(m):
    m.sync({"announcement": [announcement()]})
    m.edit_todo("- [ ]", "- [x]")
    m.sync({"announcement": [announcement()]})

    assert "announcement-1" not in m.todo
    assert "[x]" in m.completed and "announcement-1" in m.completed

    m.sync({"announcement": [announcement()]})
    assert "announcement-1" not in m.todo


def test_unchecking_in_completed_restores_the_item(m):
    m.sync({"announcement": [announcement()]})
    m.edit_todo("- [ ]", "- [x]")
    m.sync({"announcement": [announcement()]})

    path = Path(m.config.completed_file)
    path.write_text(path.read_text(encoding="utf-8").replace("- [x]", "- [ ]"), encoding="utf-8")
    m.sync({"announcement": [announcement()]})

    assert "announcement-1" in m.todo
    assert "announcement-1" not in m.completed


def test_assignment_missing_from_fetch_is_hidden_and_returns_if_it_reappears(m):
    m.sync({"assignment": [assignment()]})
    m.sync({"assignment": []})
    assert "assignment-1" not in m.todo
    assert m.store.get("assignment-1")["status"] == "open"

    m.sync({"assignment": [assignment()]})
    assert "assignment-1" in m.todo


def test_failed_fetch_never_hides_existing_items(m):
    m.sync({"assignment": [assignment()]})
    m.sync({}, errors={"assignment": "boom"})
    assert "assignment-1" in m.todo
    assert "部分失敗" in m.todo


def test_announcement_persists_when_it_slides_out_of_the_fetch_window(m):
    m.sync({"announcement": [announcement()]})
    m.sync({"announcement": []})
    assert "announcement-1" in m.todo


def test_assignment_due_date_change_is_refreshed(m):
    m.sync({"assignment": [assignment(due=datetime(2026, 9, 25, 23, 59))]})
    m.sync({"assignment": [assignment(due=datetime(2026, 10, 1, 23, 59))]})
    assert "2026-10-01 23:59" in m.todo and "2026-09-25 23:59" not in m.todo


def test_sections_and_ordering(m):
    m.sync({
        "assignment": [assignment("2", due=datetime(2026, 10, 5)), assignment("1", due=datetime(2026, 10, 1))],
        "announcement": [
            announcement("1", created=datetime(2026, 9, 10)),
            announcement("2", created=datetime(2026, 9, 12)),
        ],
    })
    todo = m.todo
    assert "## 作業" in todo and "## 課程公告" in todo
    assert todo.index("assignment-1") < todo.index("assignment-2")
    assert todo.index("announcement-2") < todo.index("announcement-1")


def test_session_expired_keeps_content_and_shows_banner(m):
    m.sync({"announcement": [announcement()]})
    m.sync({}, session_expired=True)
    assert "⚠️" in m.todo and "announcement-1" in m.todo
    assert "Session 過期" in m.todo

    m.sync({"announcement": [announcement()]})
    assert "⚠️" not in m.todo


def test_render_does_not_overwrite_a_checkbox_toggled_during_the_run(m, monkeypatch):
    m.sync({"announcement": [announcement("1"), announcement("2", title="公告B")]})

    import moodle_fetcher.markdown_writer as writer

    real_apply = writer.apply_checkboxes
    calls = {"n": 0}

    def apply_then_user_edits(store, todo, completed):
        result = real_apply(store, todo, completed)
        if calls["n"] == 0:
            calls["n"] += 1
            path = Path(m.config.todo_file)
            path.write_text(path.read_text(encoding="utf-8").replace("- [ ]", "- [x]", 1), encoding="utf-8")
        return result

    monkeypatch.setattr(writer, "apply_checkboxes", apply_then_user_edits)
    m.sync({"announcement": [announcement("1"), announcement("2", title="公告B")]})

    assert "[x]" not in m.todo
    assert m.completed.count("[x]") == 1


def test_archiving_on_one_machine_hides_the_item_on_another(tmp_path):
    remote = MemoryRemote()
    a = Machine(tmp_path, "a", remote)
    b = Machine(tmp_path, "b", remote)
    fetched = {"announcement": [announcement()]}
    a.sync(fetched)
    b.sync(fetched)
    assert "announcement-1" in b.todo

    a.edit_todo("- [ ]", "- [x]")
    a.sync(fetched)
    b.sync(fetched)

    assert "announcement-1" not in b.todo
    assert "announcement-1" in b.completed


def test_both_machines_fetching_the_same_item_creates_it_once(tmp_path):
    remote = MemoryRemote()
    a = Machine(tmp_path, "a", remote)
    b = Machine(tmp_path, "b", remote)
    fetched = {"assignment": [assignment()]}
    a.sync(fetched)
    b.sync(fetched)
    a.sync(fetched)

    assert a.todo.count("<!--id:assignment-1-->") == b.todo.count("<!--id:assignment-1-->") == 1
    assert a.store.get("assignment-1") == b.store.get("assignment-1")


def test_machine_without_a_session_still_shows_items_fetched_elsewhere(tmp_path):
    remote = MemoryRemote()
    a = Machine(tmp_path, "a", remote)
    b = Machine(tmp_path, "b", remote)
    a.sync({"announcement": [announcement()]})
    b.sync({}, session_expired=True)

    assert "announcement-1" in b.todo
    assert "⚠️" in b.todo


def test_offline_machine_keeps_working_and_catches_up(tmp_path):
    remote = MemoryRemote()
    a = Machine(tmp_path, "a", remote)
    b = Machine(tmp_path, "b", remote)
    fetched = {"announcement": [announcement()]}
    a.sync(fetched)
    b.sync(fetched)

    remote.offline = True
    a.edit_todo("- [ ]", "- [x]")
    a.sync(fetched)
    assert "announcement-1" in a.completed
    assert a.store.pending_count() > 0

    remote.offline = False
    a.sync(fetched)
    b.sync(fetched)
    assert "announcement-1" not in b.todo


def test_legacy_state_json_is_migrated_once(tmp_path):
    m = Machine(tmp_path, "a")
    legacy = Path(m.config.store_path).parent / "state.json"
    legacy.write_text(json.dumps({"archived_ids": ["announcement-1"]}), encoding="utf-8")

    _migrate_legacy_state(m.store, legacy)
    assert not legacy.exists() and legacy.with_suffix(".json.migrated").exists()

    m.sync({"announcement": [announcement()]})
    assert "announcement-1" not in m.todo
    assert "announcement-1" in m.completed


def test_remote_without_encryption_key_is_refused(tmp_path, monkeypatch):
    from moodle_fetcher.storage import open_store

    monkeypatch.delenv("TODO_SYNC_KEY", raising=False)
    config = make_config(tmp_path)
    config = AppConfig(**{**config.__dict__, "sync_url": "libsql://x.turso.io", "sync_auth_token": "t"})
    with pytest.raises(ValueError, match="加密金鑰"):
        open_store(config)
