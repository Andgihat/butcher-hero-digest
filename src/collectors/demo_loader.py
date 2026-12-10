"""Load saved fixture items for demo mode and X (Twitter) fallback."""

from __future__ import annotations

import json
from pathlib import Path

from src.collectors.base import canonicalize_url, extract_domain
from src.models import CollectorResult, CommentItem, RawItem


def load_fixture_items(
    fixture_path: Path,
    platforms: set[str] | None = None,
    source_name: str = "demo",
    mode: str = "saved",
) -> CollectorResult:
    if not fixture_path.exists():
        return CollectorResult(
            source=source_name,
            mode=mode,
            error=f"Файл фикстур не найден: {fixture_path}",
        )

    try:
        raw_list = json.loads(fixture_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return CollectorResult(
            source=source_name,
            mode=mode,
            error=f"Ошибка чтения фикстур: {exc}",
        )

    items: list[RawItem] = []
    for entry in raw_list:
        platform = entry.get("platform", "web")
        if platforms and platform not in platforms:
            continue

        comments = [
            CommentItem(
                author=c.get("author", "anon"),
                text=c.get("text", ""),
                url=c.get("url", entry.get("url", "")),
                created_utc=float(c.get("created_utc", 0.0)),
            )
            for c in entry.get("comments", [])
        ]
        last_comment_utc = max((c.created_utc for c in comments), default=0.0)
        url = entry["url"]

        items.append(
            RawItem(
                external_id=entry["external_id"],
                platform=platform,
                item_type=entry.get("item_type", "article"),
                title=entry["title"],
                url=url,
                canonical_url=canonicalize_url(url),
                author=entry.get("author", "Unknown"),
                author_handle=entry.get("author_handle", ""),
                source_domain=entry.get("source_domain") or extract_domain(url),
                flair=entry.get("flair", ""),
                published_at=entry["published_at"],
                content=entry.get("content", ""),
                referenced_url=entry.get("referenced_url", ""),
                referenced_text=entry.get("referenced_text", ""),
                is_title_only=bool(entry.get("is_title_only", False)),
                is_repost_only=bool(entry.get("is_repost_only", False)),
                comments=comments,
                last_comment_utc=last_comment_utc,
                image_urls=list(entry.get("image_urls") or []),
                topic_hint=entry.get("topic_hint", ""),
                source_mode=mode,
            )
        )

    return CollectorResult(source=source_name, mode=mode, items=items)
