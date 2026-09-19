from dataclasses import dataclass, field
from datetime import datetime

_DATETIME_FIELDS = ("due", "created")


@dataclass
class Item:
    """統一的抓取項目格式。存進 store 時攤平成欄位（時間用 ISO 字串），
    渲染 md 時再從 store 欄位還原。"""

    kind: str  # "assignment" | "announcement" | "message"
    item_id: str  # 穩定 id，例如 "assignment-12345"，用來跨次、跨機器比對
    title: str
    course: str | None = None
    due: datetime | None = None
    created: datetime | None = None
    url: str = ""
    body_markdown: str = ""
    extra: dict = field(default_factory=dict)

    def to_fields(self) -> dict:
        return {
            "kind": self.kind,
            "title": self.title,
            "course": self.course,
            "due": self.due.isoformat() if self.due else None,
            "created": self.created.isoformat() if self.created else None,
            "url": self.url,
            "body": self.body_markdown,
        }

    @classmethod
    def from_fields(cls, item_id: str, fields: dict) -> "Item":
        return cls(
            kind=fields.get("kind") or kind_of_id(item_id),
            item_id=item_id,
            title=fields.get("title") or item_id,
            course=fields.get("course"),
            due=_parse_dt(fields.get("due")),
            created=_parse_dt(fields.get("created")),
            url=fields.get("url") or "",
            body_markdown=fields.get("body") or "",
        )


def kind_of_id(item_id: str) -> str:
    return item_id.split("-", 1)[0]


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value).replace(tzinfo=None)
