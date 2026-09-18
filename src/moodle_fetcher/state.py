import json
from pathlib import Path


class StateStore:
    """記錄已經被使用者勾選歸檔的項目 id，避免歸檔後又被重新抓回來。"""

    def __init__(self, path: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            data = {}
        self._archived: set[str] = set(data.get("archived_ids", []))

    def is_archived(self, item_id: str) -> bool:
        return item_id in self._archived

    def archive(self, item_id: str) -> None:
        self._archived.add(item_id)

    def save(self) -> None:
        self.path.write_text(
            json.dumps({"archived_ids": sorted(self._archived)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
