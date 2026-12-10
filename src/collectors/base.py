"""Base collector utilities and URL canonicalization."""

from __future__ import annotations

from calendar import timegm
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "ref",
    "fbclid",
    "gclid",
    "si",
}


def canonicalize_url(url: str) -> str:
    """Normalize URL by stripping tracking params and standardizing host/path."""
    if not url:
        return ""
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    if netloc == "youtu.be":
        video_id = parsed.path.lstrip("/")
        return f"https://youtube.com/watch?v={video_id}"
    if netloc == "old.reddit.com":
        netloc = "reddit.com"

    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
    ]
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((scheme, netloc, path, "", urlencode(query_pairs), ""))


def extract_domain(url: str) -> str:
    if not url:
        return ""
    netloc = urlparse(url).netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    return netloc


def feed_entry_iso(entry: Any) -> str:
    """Normalize feedparser struct_time to UTC ISO 8601 string."""
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        ts = timegm(parsed)
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def youtube_thumbnail_url(video_id_or_url: str) -> str:
    """Return hqdefault thumbnail URL for a YouTube video ID or watch URL."""
    if not video_id_or_url:
        return ""
    vid = video_id_or_url
    if "v=" in vid:
        vid = vid.split("v=", 1)[1].split("&", 1)[0]
    elif "youtu.be/" in vid:
        vid = vid.split("youtu.be/", 1)[1].split("?", 1)[0]
    return f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else ""


def detect_platform_and_type(
    domain: str, default_platform: str = "web", default_type: str = "article"
) -> tuple[str, str]:
    """Infer platform and item_type from a link domain."""
    if "reddit.com" in domain:
        return "reddit", "discussion"
    if "youtube.com" in domain or "youtu.be" in domain:
        return "youtube", "video"
    return default_platform, default_type
