"""Filter out official studio channels, mirrors, and empty reposts while keeping independent commentary."""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any

from src.collectors.base import canonicalize_url, extract_domain
from src.models import RawItem


def _norm_set(values: list[str] | None) -> set[str]:
    return {v.strip().lower().lstrip("@") for v in (values or []) if v}


def _text_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio()


class StudioFilter:
    """Filters studio posts/mirrors while preserving independent reviews of studio announcements."""

    def __init__(self, studio_cfg: dict[str, Any]) -> None:
        self.domains = _norm_set(studio_cfg.get("domains"))
        reddit_cfg = studio_cfg.get("reddit", {})
        self.reddit_authors = _norm_set(reddit_cfg.get("authors"))
        self.official_flairs = _norm_set(reddit_cfg.get("official_announcement_flairs"))

        yt_cfg = studio_cfg.get("youtube", {})
        self.yt_authors = _norm_set(yt_cfg.get("authors"))
        self.yt_handles = _norm_set(yt_cfg.get("handles"))
        self.yt_channel_ids = _norm_set(yt_cfg.get("channel_ids"))

        x_cfg = studio_cfg.get("x", {})
        self.x_handles = _norm_set(x_cfg.get("handles"))

        steam_cfg = studio_cfg.get("steam", {})
        self.steam_publishers = _norm_set(steam_cfg.get("publishers"))
        self.steam_official_feeds = _norm_set(steam_cfg.get("official_event_types"))

    def is_official_channel(self, item: RawItem) -> bool:
        domain = (item.source_domain or extract_domain(item.url)).lower()
        if domain in self.domains:
            return True

        author_clean = item.author.lower().strip()
        handle_clean = item.author_handle.lower().strip().lstrip("@")

        if item.platform == "reddit":
            reddit_user = author_clean.removeprefix("u/")
            if reddit_user in self.reddit_authors or handle_clean in self.reddit_authors:
                return True
            if item.flair and item.flair.lower().strip() in self.official_flairs:
                return True

        if item.platform == "youtube":
            ch_id = str(item.raw_meta.get("channel_id", "")).lower().strip()
            if (
                author_clean in self.yt_authors
                or handle_clean in self.yt_handles
                or (ch_id and ch_id in self.yt_channel_ids)
            ):
                return True

        if item.platform == "x":
            if handle_clean in self.x_handles or author_clean.lstrip("@") in self.x_handles:
                return True

        if item.platform == "steam":
            feedname = str(item.raw_meta.get("feedname", "")).lower().strip()
            if author_clean in self.steam_publishers or (
                feedname and feedname in self.steam_official_feeds
            ):
                return True

        return False

    def filter_items(self, items: list[RawItem]) -> tuple[list[RawItem], list[RawItem]]:
        """Return (kept_items, excluded_items)."""
        official_items: list[RawItem] = []
        candidates: list[RawItem] = []

        for item in items:
            if self.is_official_channel(item):
                item.filter_reason = "official_studio_channel"
                official_items.append(item)
            else:
                candidates.append(item)

        official_urls = {canonicalize_url(o.url) for o in official_items if o.url}
        official_texts = [f"{o.title} {o.content}".strip() for o in official_items]

        kept: list[RawItem] = []
        excluded: list[RawItem] = list(official_items)

        for item in candidates:
            ref_canon = canonicalize_url(item.referenced_url)
            ref_domain = extract_domain(item.referenced_url)
            content_low = f"{item.title} {item.content}".lower()
            references_official = (
                (ref_canon and ref_canon in official_urls)
                or (ref_domain in self.domains)
                or (
                    "multicast" in content_low
                    and any(w in content_low for w in ("патч", "patch", "анонс", "announcement", "devlog"))
                )
            )

            # Mirror / empty repost check
            is_mirror = item.is_repost_only or item.title.lower().startswith("rt @")
            if not is_mirror and item.referenced_text and item.content:
                if _text_similarity(item.content, item.referenced_text) >= 0.85:
                    is_mirror = True
            if not is_mirror and item.content:
                for off_txt in official_texts:
                    if _text_similarity(item.content, off_txt) >= 0.85:
                        is_mirror = True
                        break

            if is_mirror:
                item.filter_reason = "official_mirror_or_repost"
                excluded.append(item)
                continue

            if references_official:
                item.discusses_official = True

            kept.append(item)

        return kept, excluded
