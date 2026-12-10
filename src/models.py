"""Core domain models for Butcher Hero Digest."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class CommentItem:
    """Single comment or reply in a discussion thread."""

    author: str
    text: str
    url: str
    created_utc: float


@dataclass
class RawItem:
    """Normalized item collected from an external source."""

    external_id: str
    platform: str  # reddit | x | youtube | web | steam
    item_type: str  # discussion | video | article | guide | review
    title: str
    url: str
    canonical_url: str
    author: str
    published_at: str  # ISO 8601
    content: str = ""
    author_handle: str = ""
    source_domain: str = ""
    flair: str = ""
    referenced_url: str = ""
    referenced_text: str = ""
    is_title_only: bool = False
    is_repost_only: bool = False
    comments: list[CommentItem] = field(default_factory=list)
    last_comment_utc: float = 0.0
    image_urls: list[str] = field(default_factory=list)
    topic_hint: str = ""
    source_mode: str = "live"  # live | saved
    raw_meta: dict[str, Any] = field(default_factory=dict)

    # Set by pipeline filters
    discusses_official: bool = False
    filter_reason: str = ""


@dataclass
class SourceStatus:
    """Execution status of a single source during a digest run."""

    source: str
    mode: str  # live | saved | disabled
    status: str  # ok | error
    items_found: int = 0
    error_message: str = ""


@dataclass
class CollectorResult:
    """Output of a collector."""

    source: str
    mode: str
    items: list[RawItem] = field(default_factory=list)
    error: str | None = None

    def to_status(self) -> SourceStatus:
        return SourceStatus(
            source=self.source,
            mode=self.mode,
            status="error" if self.error else "ok",
            items_found=len(self.items),
            error_message=self.error or "",
        )


@dataclass
class DigestCard:
    """Final summarized card rendered in the digest UI."""

    card_id: str
    digest_date: str  # YYYY-MM-DD
    headline: str
    item_type: str  # discussion | video | article | guide | review
    platforms: list[str]
    authors: list[str]
    published_at: str
    summary: str
    facts: list[str]
    opinions_and_bugs: list[str]
    author_addition: str = ""
    discusses_official: bool = False
    is_title_only: bool = False
    is_thread_update: bool = False
    links: list[dict[str, str]] = field(default_factory=list)
    topic_key: str = ""
    source_mode: str = "live"  # live | saved | mixed
    image_url: str = ""
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    )
