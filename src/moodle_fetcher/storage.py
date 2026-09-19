import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from todo_sync import Cipher, EncryptedRemote, Store, TursoRemote

from .config import AppConfig

log = logging.getLogger("moodle_fetcher.storage")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def open_store(config: AppConfig) -> Store:
    remote = None
    if config.sync_url:
        token = config.resolved_sync_token
        if not token:
            raise ValueError(
                "config 有設定 sync_url，但找不到 auth token：請設定 sync_auth_token，"
                "或環境變數 TURSO_AUTH_TOKEN"
            )
        key = config.resolved_encryption_key
        if not key:
            raise ValueError(
                "config 有設定 sync_url，但沒有加密金鑰，為了避免把明文送到遠端所以拒絕運作。"
                "請執行 `python -m todo_sync keygen` 產生金鑰，填進 sync_encryption_key"
                "（或環境變數 TODO_SYNC_KEY），每台機器都要用同一把"
            )
        remote = EncryptedRemote(TursoRemote(config.sync_url, token), Cipher.from_b64(key))

    store = Store(config.store_path, remote=remote, device_id=config.device_id or None)
    _migrate_legacy_state(store, Path(config.store_path).parent / "state.json")
    return store


def _migrate_legacy_state(store: Store, legacy_path: Path) -> None:
    """舊版把「已歸檔的 id」存在 state.json，現在改存進 store（才能跨機器同步）。
    匯入一次後把舊檔改名保留，不刪除。"""
    if not legacy_path.exists():
        return
    try:
        archived = json.loads(legacy_path.read_text(encoding="utf-8")).get("archived_ids", [])
    except (OSError, ValueError) as e:
        log.warning("讀不到舊的 state.json，略過遷移: %s", e)
        return

    imported = 0
    for item_id in archived:
        if store.get(item_id) is None:
            store.upsert(item_id, {"status": "done", "done_at": now_iso()})
            imported += 1
    legacy_path.rename(legacy_path.with_suffix(".json.migrated"))
    log.info("已把舊 state.json 的 %d 筆歸檔紀錄匯入 store", imported)
