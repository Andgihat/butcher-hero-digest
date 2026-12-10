"""End-to-end digest pipeline runner."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable
from pathlib import Path

from src.ai.summarizer import QuotaExceededError, Summarizer
from src.collectors.demo_loader import load_fixture_items
from src.collectors.reddit import RedditCollector
from src.collectors.web import WebCollector
from src.collectors.youtube import YouTubeCollector
from src.config import AppConfig
from src.models import CollectorResult, DigestCard, RawItem, SourceStatus
from src.pipeline.cluster import cluster_items
from src.pipeline.dedup import Disambiguator, filter_new_or_updated
from src.pipeline.studio_filter import StudioFilter
from src.storage.db import DigestDB


@dataclass
class RunSummary:
    overall_status: str  # ok | partial_failure | no_new_items
    digest_date: str
    new_cards_count: int
    excluded_studio_count: int
    excluded_unrelated_count: int
    ai_quota_ok: bool
    ai_error: str
    source_statuses: list[SourceStatus]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _collect_sources(cfg: AppConfig, is_demo: bool) -> list[CollectorResult]:
    fixture_path = cfg.base_dir / "data" / "demo_fixtures.json"
    if is_demo:
        return [
            load_fixture_items(fixture_path, platforms={"reddit"}, source_name="reddit", mode="saved"),
            load_fixture_items(fixture_path, platforms={"youtube"}, source_name="youtube", mode="saved"),
            load_fixture_items(fixture_path, platforms={"web", "steam"}, source_name="web", mode="saved"),
            load_fixture_items(fixture_path, platforms={"x"}, source_name="x", mode="saved"),
        ]

    results: list[CollectorResult] = []
    queries = cfg.sources.get("game", {}).get("search_queries", ["Butcher Hero"])
    src_cfg = cfg.sources.get("sources", {})

    r_cfg = src_cfg.get("reddit", {})
    if r_cfg.get("enabled", True):
        results.append(
            RedditCollector().collect(
                queries=queries,
                subreddits=r_cfg.get("subreddits", []),
                limit_per_query=int(r_cfg.get("limit_per_query", 15)),
                fetch_comments=bool(r_cfg.get("fetch_comments", True)),
            )
        )

    y_cfg = src_cfg.get("youtube", {})
    if y_cfg.get("enabled", True):
        results.append(
            YouTubeCollector().collect(
                queries=queries,
                channel_rss_urls=y_cfg.get("channel_rss_urls", []),
                search_rss_enabled=bool(y_cfg.get("search_rss_enabled", True)),
            )
        )

    w_cfg = src_cfg.get("web", {})
    if w_cfg.get("enabled", True):
        results.append(
            WebCollector().collect(
                rss_urls=w_cfg.get("rss_urls", []),
                steam_app_id=w_cfg.get("steam_app_id"),
                searxng_url=w_cfg.get("searxng_url", ""),
                queries=queries,
            )
        )

    x_cfg = src_cfg.get("x", {})
    if x_cfg.get("enabled", True):
        if x_cfg.get("rss_bridge_url"):
            results.append(
                WebCollector().collect(
                    rss_urls=[x_cfg["rss_bridge_url"]],
                    source_name="x",
                    platform="x",
                    item_type="discussion",
                )
            )
        else:
            results.append(
                load_fixture_items(fixture_path, platforms={"x"}, source_name="x", mode="saved")
            )

    return results


def run_digest_pipeline(
    cfg: AppConfig,
    db: DigestDB,
    *,
    demo: bool | None = None,
    digest_date: str | None = None,
    collectors_override: list[CollectorResult] | None = None,
    summarizer_override: Summarizer | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> RunSummary:
    """Execute one full digest collection, filtering, summarization, and storage cycle."""
    is_demo = (cfg.digest_mode == "demo") if demo is None else demo
    started_at = _utc_now_iso()
    target_date = digest_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _report(msg: str) -> None:
        if progress_cb:
            progress_cb(msg)

    _report("1/4 · Сбор публикаций из источников...")
    results = (
        collectors_override
        if collectors_override is not None
        else _collect_sources(cfg, is_demo)
    )

    source_statuses = [r.to_status() for r in results]
    all_raw: list[RawItem] = [item for r in results for item in r.items]

    _report(f"2/4 · Фильтрация студии и дублей (найдено {len(all_raw)})...")
    # 1. Remove unrelated same-name games
    disambiguator = Disambiguator(cfg.sources)
    relevant_items, unrelated_items = disambiguator.filter_items(all_raw)

    # 2. Filter studio channels & empty mirrors while keeping independent patch reviews
    studio_filter = StudioFilter(cfg.studio_channels)
    external_items, studio_excluded = studio_filter.filter_items(relevant_items)

    # 3. Idempotent dedup + thread update detection
    seen_records = db.get_seen_items()
    new_or_updated = filter_new_or_updated(external_items, seen_records)

    # 4. Cluster cross-platform topics
    clusters = cluster_items(new_or_updated)

    # 5. Summarize with quota-exhaustion protection
    summarizer = summarizer_override or Summarizer(cfg)
    ai_quota_ok = True
    ai_error = ""
    created_cards: list[DigestCard] = []

    total_clusters = len(clusters)
    for idx, cluster in enumerate(clusters, start=1):
        _report(f"3/4 · ИИ-выжимка: тема {idx} из {total_clusters}...")
        try:
            card = summarizer.summarize_cluster(cluster, target_date)
        except QuotaExceededError as exc:
            ai_quota_ok = False
            ai_error = str(exc)
            break
        except Exception as exc:
            ai_quota_ok = False
            ai_error = f"Ошибка ИИ-суммаризации: {exc}"
            break
        db.upsert_card(card)
        db.mark_items_seen(cluster)
        created_cards.append(card)

    any_source_failed = any(s.status == "error" for s in source_statuses)
    if any_source_failed or not ai_quota_ok:
        overall_status = "partial_failure"
    elif len(created_cards) == 0:
        overall_status = "no_new_items"
    else:
        overall_status = "ok"

    finished_at = _utc_now_iso()
    db.record_run(
        started_at=started_at,
        finished_at=finished_at,
        mode="demo" if is_demo else "live",
        overall_status=overall_status,
        new_cards_count=len(created_cards),
        excluded_studio_count=len(studio_excluded),
        excluded_unrelated_count=len(unrelated_items),
        ai_quota_ok=ai_quota_ok,
        ai_error=ai_error,
        source_statuses=source_statuses,
    )

    return RunSummary(
        overall_status=overall_status,
        digest_date=target_date,
        new_cards_count=len(created_cards),
        excluded_studio_count=len(studio_excluded),
        excluded_unrelated_count=len(unrelated_items),
        ai_quota_ok=ai_quota_ok,
        ai_error=ai_error,
        source_statuses=source_statuses,
    )
