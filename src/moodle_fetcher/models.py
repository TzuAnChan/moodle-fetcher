from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Item:
    """統一的抓取項目格式，寫進 Todo.md 與 source 檔案前都會轉成這個形狀。"""

    kind: str  # "assignment" | "announcement" | "message"
    item_id: str  # 穩定 id，例如 "assignment-12345"，用來跨次同步比對
    title: str
    course: str | None = None
    due: datetime | None = None  # 排序/截止用（主要給 assignment）
    created: datetime | None = None  # 公告/訊息的發佈時間，用來做 lookback 篩選
    url: str = ""
    body_markdown: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def sort_key(self) -> datetime:
        return self.due or self.created or datetime.min
