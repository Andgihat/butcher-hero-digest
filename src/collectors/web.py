"""Live collector for gaming websites, blogs (RSS), and Steam News."""

from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime, timezone

import feedparser
import httpx

from src.collectors.base import (
    canonicalize_url,
    detect_platform_and_type,
    extract_domain,
    feed_entry_iso,
    youtube_thumbnail_url,
)
from src.models import CollectorResult, RawItem

HTML_TAG_RE = re.compile(r"<[^>]+>")


def _clean_html(raw: str) -> str:
    unescaped = html.unescape(raw or "")
    return re.sub(r"\s+", " ", HTML_TAG_RE.sub(" ", unescaped)).strip()


class WebCollector:
    """Collects articles and news from RSS feeds and optional Steam News API."""

    def __init__(self, timeout: float = 12.0) -> None:
        self.timeout = timeout

    def collect(
        self,
        rss_urls: list[str],
        steam_app_id: int | None = None,
        *,
        searxng_url: str = "",
        queries: list[str] | None = None,
        source_name: str = "web",
        platform: str = "web",
        item_type: str = "article",
    ) -> CollectorResult:
        items_by_url: dict[str, RawItem] = {}
        errors: list[str] = []

        with httpx.Client(
            timeout=self.timeout,
            headers={"User-Agent": "ButcherHeroDigest/0.1"},
            follow_redirects=True,
        ) as client:
            for rss_url in rss_urls:
                try:
                    resp = client.get(rss_url)
                    resp.raise_for_status()
                    feed = feedparser.parse(resp.text)
                    for entry in feed.entries[:20]:
                        link = entry.get("link", "")
                        canon = canonicalize_url(link)
                        if not canon or canon in items_by_url:
                            continue
                        summary = _clean_html(entry.get("summary") or entry.get("description") or "")
                        source_info = entry.get("source") or {}
                        source_href = source_info.get("href", "") if isinstance(source_info, dict) else ""
                        author = (
                            entry.get("author")
                            or (source_info.get("title") if isinstance(source_info, dict) else "")
                            or extract_domain(source_href or link)
                        )
                        ext_hash = hashlib.sha1(canon.encode("utf-8")).hexdigest()[:12]
                        imgs: list[str] = []
                        for mt in entry.get("media_thumbnail") or []:
                            if isinstance(mt, dict) and mt.get("url", "").startswith("http"):
                                imgs.append(mt["url"])
                        for mc in entry.get("media_content") or []:
                            if isinstance(mc, dict) and mc.get("url", "").startswith("http"):
                                imgs.append(mc["url"])
                        items_by_url[canon] = RawItem(
                            external_id=f"{platform}_{ext_hash}",
                            platform=platform,
                            item_type=item_type,
                            title=_clean_html(entry.get("title") or ""),
                            url=link,
                            canonical_url=canon,
                            author=author,
                            source_domain=extract_domain(source_href or link),
                            published_at=feed_entry_iso(entry),
                            content=summary,
                            is_title_only=len(summary) < 30,
                            image_urls=imgs[:3],
                        )
                except Exception as exc:
                    errors.append(f"RSS: {exc}")

            if steam_app_id:
                try:
                    resp = client.get(
                        "https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/",
                        params={"appid": steam_app_id, "count": 15, "maxlength": 800},
                    )
                    resp.raise_for_status()
                    news_items = resp.json().get("appnews", {}).get("newsitems", [])
                    for n in news_items:
                        link = n.get("url", "")
                        canon = canonicalize_url(link)
                        if not canon or canon in items_by_url:
                            continue
                        body = _clean_html(n.get("contents") or "")
                        ts = float(n.get("date") or 0)
                        pub = (
                            datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")
                            if ts > 0
                            else datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                        )
                        items_by_url[canon] = RawItem(
                            external_id=f"steam_{n.get('gid', canon)}",
                            platform="steam",
                            item_type="article",
                            title=_clean_html(n.get("title") or ""),
                            url=link,
                            canonical_url=canon,
                            author=n.get("author") or n.get("feedlabel") or "Steam Community",
                            source_domain=extract_domain(link),
                            published_at=pub,
                            content=body,
                            is_title_only=not bool(body),
                            raw_meta={"feedname": n.get("feedname", "")},
                        )
                except Exception as exc:
                    errors.append(f"Steam: {exc}")

            searxng_used = False
            if searxng_url:
                for q in (queries or ["Butcher Hero"])[:3]:
                    try:
                        resp = client.get(
                            searxng_url,
                            params={"q": q, "format": "json"},
                        )
                        resp.raise_for_status()
                        searxng_used = True
                        for entry in resp.json().get("results", [])[:10]:
                            self._add_search_result(
                                items_by_url,
                                link=entry.get("url", ""),
                                title=entry.get("title") or "",
                                snippet=entry.get("content") or "",
                                published_at=entry.get("publishedDate") or "",
                                default_platform=platform,
                                default_type=item_type,
                            )
                    except Exception:
                        # Local SearXNG is optional; fallback to ddgs below
                        pass

            if not searxng_used:
                try:
                    from ddgs import DDGS

                    with DDGS() as ddgs:
                        for q in (queries or ["Butcher Hero"])[:3]:
                            for entry in ddgs.text(q, max_results=8):
                                self._add_search_result(
                                    items_by_url,
                                    link=entry.get("href", ""),
                                    title=entry.get("title") or "",
                                    snippet=entry.get("body") or "",
                                    published_at="",
                                    default_platform=platform,
                                    default_type=item_type,
                                )
                except Exception as exc:
                    errors.append(f"Поиск DDGS: {exc}")

        if errors and not items_by_url:
            return CollectorResult(
                source=source_name,
                mode="live",
                items=[],
                error=f"Источники недоступны: {'; '.join(errors[:2])}",
            )

        return CollectorResult(
            source=source_name,
            mode="live",
            items=list(items_by_url.values()),
            error=f"Частичная ошибка: {'; '.join(errors[:2])}" if errors else None,
        )

    @staticmethod
    def _add_search_result(
        items_by_url: dict[str, RawItem],
        *,
        link: str,
        title: str,
        snippet: str,
        published_at: str,
        default_platform: str,
        default_type: str,
    ) -> None:
        canon = canonicalize_url(link)
        if not canon or canon in items_by_url:
            return
        domain = extract_domain(link)
        detected_platform, detected_type = detect_platform_and_type(
            domain, default_platform, default_type
        )

        clean_snippet = _clean_html(snippet)
        ext_hash = hashlib.sha1(canon.encode("utf-8")).hexdigest()[:12]
        thumb = youtube_thumbnail_url(canon) if detected_platform == "youtube" else ""
        imgs = [thumb] if thumb else []
        items_by_url[canon] = RawItem(
            external_id=f"{detected_platform}_{ext_hash}",
            platform=detected_platform,
            item_type=detected_type,
            title=_clean_html(title),
            url=link,
            canonical_url=canon,
            author=domain or "Web",
            source_domain=domain,
            published_at=published_at
            or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            content=clean_snippet,
            is_title_only=len(clean_snippet) < 20,
            image_urls=imgs,
        )
