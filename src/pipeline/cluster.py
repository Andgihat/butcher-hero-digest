"""Clusters items discussing the same topic across multiple platforms."""

from __future__ import annotations

import re

from src.models import RawItem

STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "butcher",
    "hero",
    "game",
    "anyone",
    "else",
    "stuck",
    "что",
    "как",
    "для",
    "или",
    "это",
}


def _keywords(text: str) -> set[str]:
    tokens = re.findall(r"[a-zA-Zа-яА-ЯёЁ0-9]{4,}", text.lower())
    return {t for t in tokens if t not in STOPWORDS}


def cluster_items(items: list[RawItem]) -> list[list[RawItem]]:
    """Group items that share explicit topic_hint or significant keyword overlap."""
    clusters: list[list[RawItem]] = []

    for item in items:
        item_kw = _keywords(f"{item.title} {item.content}")
        placed = False

        for cluster in clusters:
            rep = cluster[0]
            if item.topic_hint and rep.topic_hint:
                if item.topic_hint == rep.topic_hint:
                    cluster.append(item)
                    placed = True
                    break
                continue

            rep_kw = _keywords(f"{rep.title} {rep.content}")
            overlap = item_kw & rep_kw
            if len(overlap) >= 3 and item.platform != rep.platform:
                cluster.append(item)
                placed = True
                break

        if not placed:
            clusters.append([item])

    return clusters
