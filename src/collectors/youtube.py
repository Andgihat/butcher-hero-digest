"""Live collector for YouTube via channel RSS feeds and search feed."""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from urllib.parse import quote_plus

import feedparser
import httpx

from src.collectors.base import canonicalize_url, feed_entry_iso, youtube_thumbnail_url
from src.models import CollectorResult, RawItem


class YouTubeCollector:
    """Collects YouTube videos from RSS feeds or public search HTML."""

    def __init__(self, timeout: float = 12.0) -> None:
        self.timeout = timeout

    def collect(
        self,
        queries: list[str],
        channel_rss_urls: list[str] | None = None,
        search_rss_enabled: bool = True,
    ) -> CollectorResult:
        items_by_url: dict[str, RawItem] = {}

        errors: list[str] = []
        with httpx.Client(
            timeout=self.timeout,
            headers={"User-Agent": "Mozilla/5.0 (compatible; ButcherHeroDigest/0.1)"},
            follow_redirects=True,
        ) as client:
            for rss_url in channel_rss_urls or []:
                try:
                    resp = client.get(rss_url)
                    resp.raise_for_status()
                    self._ingest_rss(resp.text, items_by_url)
                except Exception as exc:
                    errors.append(f"RSS {rss_url}: {exc}")

            if search_rss_enabled and queries:
                for q in queries[:3]:
                    try:
                        url = f"https://www.youtube.com/results?search_query={quote_plus(q)}"
                        resp = client.get(url)
                        resp.raise_for_status()
                        self._ingest_search_html(resp.text, items_by_url)
                    except Exception as exc:
                        short = str(exc).splitlines()[0]
                        if "11001" in short or "getaddrinfo" in short:
                            short = "youtube.com недоступен в текущей сети (DNS не отвечает)"
                        errors.append(f"поиск '{q}': {short}")

        if errors and not items_by_url:
            return CollectorResult(
                source="youtube",
                mode="live",
                items=[],
                error=f"YouTube недоступен: {'; '.join(errors[:2])}",
            )

        return CollectorResult(
            source="youtube",
            mode="live",
            items=list(items_by_url.values()),
            error=f"Частичная ошибка YouTube: {'; '.join(errors[:2])}" if errors else None,
        )

    @staticmethod
    def _ingest_rss(xml_text: str, items_by_url: dict[str, RawItem]) -> None:
        feed = feedparser.parse(xml_text)
        for entry in feed.entries[:15]:
            link = entry.get("link", "")
            canon = canonicalize_url(link)
            if not canon or canon in items_by_url:
                continue
            summary = html.unescape((entry.get("summary") or "").strip())
            vid = entry.get("yt_videoid", "")
            thumb = youtube_thumbnail_url(vid)
            items_by_url[canon] = RawItem(
                external_id=f"yt_{vid or canon}",
                platform="youtube",
                item_type="video",
                title=html.unescape((entry.get("title") or "").strip()),
                url=link,
                canonical_url=canon,
                author=entry.get("author", "YouTube Creator"),
                source_domain="youtube.com",
                published_at=feed_entry_iso(entry),
                content=summary,
                is_title_only=not bool(summary),
                image_urls=[thumb] if thumb else [],
                raw_meta={"channel_id": entry.get("yt_channelid", "")},
            )

    @staticmethod
    def _ingest_search_html(html_text: str, items_by_url: dict[str, RawItem]) -> None:
        matches = re.findall(
            r'"videoRenderer":\{"videoId":"([a-zA-Z0-9_-]{11})".*?"title":\{"runs":\[\{"text":"([^"\\]*(?:\\.[^"\\]*)*)"\}',
            html_text,
        )
        for vid, raw_title in matches[:10]:
            video_url = f"https://www.youtube.com/watch?v={vid}"
            canon = canonicalize_url(video_url)
            if canon in items_by_url:
                continue
            clean_title = html.unescape(
                raw_title.replace("\\u0026", "&").replace('\\"', '"')
            )
            thumb = youtube_thumbnail_url(vid)
            items_by_url[canon] = RawItem(
                external_id=f"yt_{vid}",
                platform="youtube",
                item_type="video",
                title=clean_title,
                url=video_url,
                canonical_url=canon,
                author="YouTube Search",
                source_domain="youtube.com",
                published_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                content="",
                is_title_only=True,
                image_urls=[thumb] if thumb else [],
            )
