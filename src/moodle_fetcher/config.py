import os
from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class AppConfig:
    moodle_url: str
    todo_file: str
    source_dir: str
    source_vault_prefix: str
    store_path: str = "./data/store.db"
    sync_url: str = ""
    sync_auth_token: str = ""
    sync_encryption_key: str = ""
    device_id: str = ""
    browser_profile_dir: str = "./browser-profile"
    fetch_assignments: bool = True
    fetch_announcements: bool = True
    fetch_messages: bool = True
    assignment_lookahead_days: int = 60
    assignment_overdue_lookback_days: int = 14
    announcement_lookback_days: int = 14
    message_lookback_days: int = 14

    @property
    def moodle_url_stripped(self) -> str:
        return self.moodle_url.rstrip("/")

    @property
    def completed_file(self) -> str:
        todo = Path(self.todo_file)
        return str(todo.with_name(todo.stem.replace("Todo", "Completed") + todo.suffix))

    @property
    def resolved_encryption_key(self) -> str:
        return self.sync_encryption_key or os.environ.get("TODO_SYNC_KEY", "")

    @property
    def resolved_sync_token(self) -> str:
        return self.sync_auth_token or os.environ.get("TURSO_AUTH_TOKEN", "")


def load_config(path: str = "config.yaml") -> AppConfig:
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(
            f"Config file not found: {path}\n"
            "複製 config.yaml.example 為 config.yaml 並修改內容。"
        )

    with open(config_path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    required = ["moodle_url", "todo_file", "source_dir", "source_vault_prefix"]
    missing = [k for k in required if k not in raw]
    if missing:
        raise ValueError(f"Config 缺少必要欄位: {', '.join(missing)}")

    return AppConfig(**{
        k: v for k, v in raw.items()
        if k in AppConfig.__dataclass_fields__
    })
