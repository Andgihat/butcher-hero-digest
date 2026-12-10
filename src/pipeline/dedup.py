"""Disambiguation (same-name games) and deduplication against stored items."""

from __future__ import annotations

from typing import Any

from src.models import RawItem


class Disambiguator:
    """Filters out unrelated games with overlapping names (e.g. Dota 2 Pudge / Butcher)."""

    def __init__(self, sources_cfg: dict[str, Any]) -> None:
        game_cfg = sources_cfg.get("game", {})
        self.positive_markers = [m.lower() for m in game_cfg.get("positive_markers", [])]
        self.exclude_terms = [t.lower() for t in game_cfg.get("disambiguation_exclude_terms", [])]

    def is_relevant(self, item: RawItem) -> bool:
        haystack = " ".join(
            [
                item.title,
                item.content,
                item.url,
                " ".join(c.text for c in item.comments),
            ]
        ).lower()

        has_exclude = any(term in haystack for term in self.exclude_terms)
        strong_markers = [
            m for m in self.positive_markers if m != "butcher hero"
        ]
        has_strong_positive = any(m in haystack for m in strong_markers)

        if has_exclude and not has_strong_positive:
            return False

        return any(m in haystack for m in self.positive_markers)

    def filter_items(self, items: list[RawItem]) -> tuple[list[RawItem], list[RawItem]]:
        kept: list[RawItem] = []
        excluded: list[RawItem] = []
        for item in items:
            if self.is_relevant(item):
                kept.append(item)
            else:
                item.filter_reason = "unrelated_same_name_game"
                excluded.append(item)
        return kept, excluded


def filter_new_or_updated(
    items: list[RawItem],
    seen_records: dict[str, float],
) -> list[RawItem]:
    """Keep items not yet seen, OR old threads that gained newer comments."""
    result: list[RawItem] = []
    seen_urls_in_batch: set[str] = set()

    for item in items:
        key = item.canonical_url or item.external_id
        if key in seen_urls_in_batch:
            continue
        seen_urls_in_batch.add(key)

        prev_comment_utc = seen_records.get(key)
        if prev_comment_utc is None:
            result.append(item)
        elif item.last_comment_utc > prev_comment_utc:
            item.raw_meta["is_thread_update"] = True
            result.append(item)

    return result
