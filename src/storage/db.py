"""SQLite persistence for seen items, digest cards, and run logs."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from src.models import DigestCard, RawItem, SourceStatus


class DigestDB:
    """Thread-safe SQLite wrapper for Butcher Hero Digest."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS seen_items (
                    canonical_url TEXT PRIMARY KEY,
                    external_id TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    last_comment_utc REAL NOT NULL DEFAULT 0.0,
                    first_seen_at TEXT NOT NULL DEFAULT (datetime('now'))
                );

                CREATE TABLE IF NOT EXISTS digest_cards (
                    card_id TEXT PRIMARY KEY,
                    digest_date TEXT NOT NULL,
                    headline TEXT NOT NULL,
                    item_type TEXT NOT NULL,
                    platforms_json TEXT NOT NULL,
                    authors_json TEXT NOT NULL,
                    published_at TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    facts_json TEXT NOT NULL,
                    opinions_json TEXT NOT NULL,
                    author_addition TEXT NOT NULL DEFAULT '',
                    discusses_official INTEGER NOT NULL DEFAULT 0,
                    is_title_only INTEGER NOT NULL DEFAULT 0,
                    is_thread_update INTEGER NOT NULL DEFAULT 0,
                    links_json TEXT NOT NULL,
                    topic_key TEXT NOT NULL DEFAULT '',
                    source_mode TEXT NOT NULL DEFAULT 'live',
                    image_url TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_cards_date ON digest_cards(digest_date);

                CREATE TABLE IF NOT EXISTS run_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    overall_status TEXT NOT NULL,
                    new_cards_count INTEGER NOT NULL DEFAULT 0,
                    excluded_studio_count INTEGER NOT NULL DEFAULT 0,
                    excluded_unrelated_count INTEGER NOT NULL DEFAULT 0,
                    ai_quota_ok INTEGER NOT NULL DEFAULT 1,
                    ai_error TEXT NOT NULL DEFAULT '',
                    source_statuses_json TEXT NOT NULL
                );
                """
            )
            cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(digest_cards)").fetchall()
            }
            if "source_mode" not in cols:
                conn.execute(
                    "ALTER TABLE digest_cards ADD COLUMN source_mode TEXT NOT NULL DEFAULT 'saved'"
                )
            if "image_url" not in cols:
                conn.execute(
                    "ALTER TABLE digest_cards ADD COLUMN image_url TEXT NOT NULL DEFAULT ''"
                )

    def get_seen_items(self) -> dict[str, float]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT canonical_url, last_comment_utc FROM seen_items"
            ).fetchall()
            return {r["canonical_url"]: float(r["last_comment_utc"]) for r in rows}

    def mark_items_seen(self, items: list[RawItem]) -> None:
        with self._connect() as conn:
            for item in items:
                key = item.canonical_url or item.external_id
                conn.execute(
                    """
                    INSERT INTO seen_items (canonical_url, external_id, platform, last_comment_utc)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(canonical_url) DO UPDATE SET
                        last_comment_utc = MAX(seen_items.last_comment_utc, excluded.last_comment_utc)
                    """,
                    (key, item.external_id, item.platform, item.last_comment_utc),
                )

    def upsert_card(self, card: DigestCard) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO digest_cards (
                    card_id, digest_date, headline, item_type,
                    platforms_json, authors_json, published_at, summary,
                    facts_json, opinions_json, author_addition,
                    discusses_official, is_title_only, is_thread_update,
                    links_json, topic_key, source_mode, image_url, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(card_id) DO UPDATE SET
                    headline = excluded.headline,
                    platforms_json = excluded.platforms_json,
                    authors_json = excluded.authors_json,
                    published_at = excluded.published_at,
                    summary = excluded.summary,
                    facts_json = excluded.facts_json,
                    opinions_json = excluded.opinions_json,
                    author_addition = excluded.author_addition,
                    discusses_official = excluded.discusses_official,
                    is_title_only = excluded.is_title_only,
                    is_thread_update = excluded.is_thread_update,
                    links_json = excluded.links_json,
                    source_mode = excluded.source_mode,
                    image_url = excluded.image_url
                """,
                (
                    card.card_id,
                    card.digest_date,
                    card.headline,
                    card.item_type,
                    json.dumps(card.platforms, ensure_ascii=False),
                    json.dumps(card.authors, ensure_ascii=False),
                    card.published_at,
                    card.summary,
                    json.dumps(card.facts, ensure_ascii=False),
                    json.dumps(card.opinions_and_bugs, ensure_ascii=False),
                    card.author_addition,
                    int(card.discusses_official),
                    int(card.is_title_only),
                    int(card.is_thread_update),
                    json.dumps(card.links, ensure_ascii=False),
                    card.topic_key,
                    card.source_mode,
                    card.image_url,
                    card.created_at,
                ),
            )

    def get_cards_by_date(self, digest_date: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if digest_date:
                rows = conn.execute(
                    "SELECT * FROM digest_cards WHERE digest_date = ? ORDER BY published_at DESC",
                    (digest_date,),
                ).fetchall()
            else:
                latest_date = self.get_latest_date()
                if not latest_date:
                    return []
                rows = conn.execute(
                    "SELECT * FROM digest_cards WHERE digest_date = ? ORDER BY published_at DESC",
                    (latest_date,),
                ).fetchall()

        return [self._row_to_card(r) for r in rows]

    def get_latest_date(self) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT digest_date FROM digest_cards ORDER BY digest_date DESC LIMIT 1"
            ).fetchone()
            return row["digest_date"] if row else None

    def get_available_dates(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT digest_date, COUNT(*) as count
                FROM digest_cards
                GROUP BY digest_date
                ORDER BY digest_date DESC
                """
            ).fetchall()
            return [{"date": r["digest_date"], "count": r["count"]} for r in rows]

    def record_run(
        self,
        *,
        started_at: str,
        finished_at: str,
        mode: str,
        overall_status: str,
        new_cards_count: int,
        excluded_studio_count: int,
        excluded_unrelated_count: int,
        ai_quota_ok: bool,
        ai_error: str,
        source_statuses: list[SourceStatus],
    ) -> None:
        serialized = [
            {
                "source": s.source,
                "mode": s.mode,
                "status": s.status,
                "items_found": s.items_found,
                "error_message": s.error_message,
            }
            for s in source_statuses
        ]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO run_logs (
                    started_at, finished_at, mode, overall_status,
                    new_cards_count, excluded_studio_count, excluded_unrelated_count,
                    ai_quota_ok, ai_error, source_statuses_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    started_at,
                    finished_at,
                    mode,
                    overall_status,
                    new_cards_count,
                    excluded_studio_count,
                    excluded_unrelated_count,
                    int(ai_quota_ok),
                    ai_error,
                    json.dumps(serialized, ensure_ascii=False),
                ),
            )

    def get_latest_run(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM run_logs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            return {
                "id": row["id"],
                "started_at": row["started_at"],
                "finished_at": row["finished_at"],
                "mode": row["mode"],
                "overall_status": row["overall_status"],
                "new_cards_count": row["new_cards_count"],
                "excluded_studio_count": row["excluded_studio_count"],
                "excluded_unrelated_count": row["excluded_unrelated_count"],
                "ai_quota_ok": bool(row["ai_quota_ok"]),
                "ai_error": row["ai_error"],
                "source_statuses": json.loads(row["source_statuses_json"]),
            }

    @staticmethod
    def _row_to_card(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "card_id": row["card_id"],
            "digest_date": row["digest_date"],
            "headline": row["headline"],
            "item_type": row["item_type"],
            "platforms": json.loads(row["platforms_json"]),
            "authors": json.loads(row["authors_json"]),
            "published_at": row["published_at"],
            "summary": row["summary"],
            "facts": json.loads(row["facts_json"]),
            "opinions_and_bugs": json.loads(row["opinions_json"]),
            "author_addition": row["author_addition"],
            "discusses_official": bool(row["discusses_official"]),
            "is_title_only": bool(row["is_title_only"]),
            "is_thread_update": bool(row["is_thread_update"]),
            "links": json.loads(row["links_json"]),
            "topic_key": row["topic_key"],
            "source_mode": row["source_mode"] if "source_mode" in row.keys() else "saved",
            "image_url": row["image_url"] if "image_url" in row.keys() else "",
            "created_at": row["created_at"],
        }
