from pathlib import Path

import pytest

import moodle_fetcher.fetcher as fetcher
from moodle_fetcher.auth import MoodleUnreachableError
from moodle_fetcher.config import AppConfig
from moodle_fetcher.models import Item


@pytest.fixture
def config(tmp_path):
    return AppConfig(
        moodle_url="https://moodle.invalid",
        todo_file=str(tmp_path / "Moodle Todo.md"),
        source_dir=str(tmp_path / "Source"),
        source_vault_prefix="Tool/Moodle Source",
        store_path=str(tmp_path / "store.db"),
        device_id="test",
    )


def _announcement():
    return Item(kind="announcement", item_id="announcement-1", title="公告A", body_markdown="內容")


def test_offline_run_does_not_crash_and_keeps_showing_local_data(config, monkeypatch):
    def online(cfg, status, fetched):
        fetched["announcement"] = [_announcement()]

    def offline(cfg, status, fetched):
        raise MoodleUnreachableError("net::ERR_INTERNET_DISCONNECTED")

    monkeypatch.setattr(fetcher, "_fetch_all", online)
    fetcher.run_sync(config)
    monkeypatch.setattr(fetcher, "_fetch_all", offline)
    fetcher.run_sync(config)

    todo = Path(config.todo_file).read_text(encoding="utf-8")
    assert "announcement-1" in todo
    assert "Moodle 無法連線" in todo
    assert "⚠️" not in todo


def test_partial_fetch_before_disconnect_is_kept(config, monkeypatch):
    def flaky(cfg, status, fetched):
        fetched["announcement"] = [_announcement()]
        raise MoodleUnreachableError("connection lost mid-way")

    monkeypatch.setattr(fetcher, "_fetch_all", flaky)
    fetcher.run_sync(config)
    assert "announcement-1" in Path(config.todo_file).read_text(encoding="utf-8")
