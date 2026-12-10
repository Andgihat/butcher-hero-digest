"""Live collector for Reddit using public JSON endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
import html
import time
from typing import Any

import feedparser
import httpx

from src.collectors.base import canonicalize_url, feed_entry_iso
from src.models import CollectorResult, CommentItem, RawItem

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _iso_from_utc(ts: float | int | None) -> str:
    if not ts:
        return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat().replace(
        "+00:00", "Z"
    )


class RedditCollector:
    """Fetches Reddit posts and top comments via public JSON API."""

    def __init__(self, timeout: float = 12.0) -> None:
        self.timeout = timeout

    def collect(
        self,
        queries: list[str],
        subreddits: list[str],
        limit_per_query: int = 15,
        fetch_comments: bool = True,
    ) -> CollectorResult:
        items_by_id: dict[str, RawItem] = {}
        headers = {"User-Agent": USER_AGENT}

        errors: list[str] = []
        with httpx.Client(timeout=self.timeout, headers=headers, follow_redirects=True) as client:
            for q in queries:
                try:
                    resp = client.get(
                        "https://www.reddit.com/search.json",
                        params={"q": q, "sort": "new", "limit": limit_per_query, "t": "month"},
                    )
                    if resp.status_code == 403:
                        rss_resp = client.get(
                            "https://www.reddit.com/search.rss",
                            params={"q": q, "sort": "new", "limit": limit_per_query, "t": "month"},
                        )
                        rss_resp.raise_for_status()
                        self._ingest_rss(rss_resp.text, items_by_id)
                    else:
                        resp.raise_for_status()
                        self._ingest_listing(resp.json(), items_by_id, client if fetch_comments else None)
                    time.sleep(0.25)
                except Exception as exc:
                    short = str(exc).splitlines()[0]
                    errors.append(f"поиск '{q}': {short}")

            for sub in subreddits:
                try:
                    resp = client.get(
                        f"https://www.reddit.com/r/{sub}/new.json",
                        params={"limit": limit_per_query},
                    )
                    if resp.status_code == 404:
                        continue
                    if resp.status_code == 403:
                        rss_resp = client.get(f"https://www.reddit.com/r/{sub}/new.rss")
                        if rss_resp.status_code == 404:
                            continue
                        rss_resp.raise_for_status()
                        self._ingest_rss(rss_resp.text, items_by_id)
                    else:
                        resp.raise_for_status()
                        self._ingest_listing(resp.json(), items_by_id, client if fetch_comments else None)
                    time.sleep(0.25)
                except Exception as exc:
                    short = str(exc).splitlines()[0]
                    errors.append(f"r/{sub}: {short}")

        if errors and not items_by_id:
            return CollectorResult(
                source="reddit",
                mode="live",
                items=[],
                error=f"Reddit недоступен: {'; '.join(errors[:2])}",
            )

        return CollectorResult(
            source="reddit",
            mode="live",
            items=list(items_by_id.values()),
            error=f"Частичная ошибка Reddit: {'; '.join(errors[:2])}" if errors else None,
        )

    def _ingest_listing(
        self,
        payload: dict[str, Any],
        items_by_id: dict[str, RawItem],
        client: httpx.Client | None,
    ) -> None:
        children = payload.get("data", {}).get("children", [])
        for child in children:
            data = child.get("data", {})
            post_id = data.get("id")
            if not post_id or post_id in items_by_id:
                continue

            permalink = data.get("permalink", "")
            full_url = f"https://www.reddit.com{permalink}" if permalink else data.get("url", "")
            selftext = html.unescape((data.get("selftext") or "").strip())
            comments: list[CommentItem] = []
            if client and permalink:
                comments = self._fetch_comments(client, permalink)

            last_comment_utc = max((c.created_utc for c in comments), default=0.0)
            image_urls: list[str] = []
            preview_imgs = data.get("preview", {}).get("images", [])
            if preview_imgs and isinstance(preview_imgs, list):
                src_url = preview_imgs[0].get("source", {}).get("url", "")
                if src_url.startswith("http"):
                    image_urls.append(html.unescape(src_url))
            thumb = data.get("thumbnail", "")
            if isinstance(thumb, str) and thumb.startswith("http") and thumb not in image_urls:
                image_urls.append(thumb)

            items_by_id[post_id] = RawItem(
                external_id=f"reddit_{post_id}",
                platform="reddit",
                item_type="discussion",
                title=html.unescape((data.get("title") or "").strip()),
                url=full_url,
                canonical_url=canonicalize_url(full_url),
                author=f"u/{data.get('author', 'deleted')}",
                author_handle=data.get("author", ""),
                source_domain="reddit.com",
                flair=(data.get("link_flair_text") or "").strip(),
                published_at=_iso_from_utc(data.get("created_utc")),
                content=selftext,
                referenced_url=data.get("url", "") if not data.get("is_self") else "",
                is_title_only=not bool(selftext or comments),
                comments=comments,
                last_comment_utc=last_comment_utc,
                image_urls=image_urls,
                raw_meta={"subreddit": data.get("subreddit", ""), "score": data.get("score", 0)},
            )

    def _ingest_rss(self, xml_text: str, items_by_id: dict[str, RawItem]) -> None:
        feed = feedparser.parse(xml_text)
        for entry in feed.entries[:15]:
            link = entry.get("link", "")
            canon = canonicalize_url(link)
            post_id = entry.get("id") or canon
            if not post_id or post_id in items_by_id:
                continue
            summary = html.unescape((entry.get("summary") or "").strip())
            items_by_id[post_id] = RawItem(
                external_id=f"reddit_{post_id}",
                platform="reddit",
                item_type="discussion",
                title=html.unescape((entry.get("title") or "").strip()),
                url=link,
                canonical_url=canon,
                author=entry.get("author") or "Reddit",
                source_domain="reddit.com",
                published_at=feed_entry_iso(entry),
                content=summary,
                is_title_only=not bool(summary),
            )

    def _fetch_comments(self, client: httpx.Client, permalink: str) -> list[CommentItem]:
        try:
            resp = client.get(f"https://www.reddit.com{permalink}.json", params={"limit": 15, "sort": "new"})
            if resp.status_code != 200:
                return []
            data = resp.json()
            if not isinstance(data, list) or len(data) < 2:
                return []
            comments: list[CommentItem] = []
            for child in data[1].get("data", {}).get("children", []):
                c = child.get("data", {})
                body = html.unescape((c.get("body") or "").strip())
                if not body or body in ("[deleted]", "[removed]"):
                    continue
                comments.append(
                    CommentItem(
                        author=f"u/{c.get('author', 'anon')}",
                        text=body[:600],
                        url=f"https://www.reddit.com{c.get('permalink', permalink)}",
                        created_utc=float(c.get("created_utc") or 0.0),
                    )
                )
            return comments[:10]
        except Exception:
            return []
