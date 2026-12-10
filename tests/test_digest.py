"""Automated tests for Butcher Hero Daily Digest."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from src.ai.summarizer import QuotaExceededError, Summarizer
from src.config import AppConfig
from src.models import CollectorResult, CommentItem, RawItem
from src.pipeline.runner import run_digest_pipeline
from src.storage.db import DigestDB
from src.web.app import create_app


def _make_test_config(tmp_path: Path) -> AppConfig:
    base_dir = Path(__file__).resolve().parent.parent
    cfg = AppConfig.load(base_dir=base_dir)
    cfg.db_path = tmp_path / "test_digest.db"
    cfg.digest_mode = "demo"
    cfg.ai_provider = "demo"
    return cfg


def test_studio_official_post_and_mirror_excluded(tmp_path: Path) -> None:
    """Официальный пост студии и его пустой перепост/зеркало должны исключаться."""
    # 1. Без фильтра студии эти посты реально попадают в дайджест
    cfg_no_filter = _make_test_config(tmp_path)
    cfg_no_filter.db_path = tmp_path / "no_filter.db"
    cfg_no_filter.studio_channels = {}
    db_no_filter = DigestDB(cfg_no_filter.db_path)
    unfiltered_summary = run_digest_pipeline(
        cfg_no_filter, db_no_filter, demo=True, digest_date="2026-12-10"
    )
    unfiltered_links = [
        lnk["url"]
        for c in db_no_filter.get_cards_by_date("2026-12-10")
        for lnk in c["links"]
    ]
    assert unfiltered_summary.excluded_studio_count == 0
    assert "https://multicastgames.com/news/butcher-hero-patch-0-8-4" in unfiltered_links
    assert "https://x.com/idle_news_bot/status/2001001" in unfiltered_links

    # 2. С включённым фильтром студии те же самые посты полностью отсеиваются
    cfg = _make_test_config(tmp_path)
    db = DigestDB(cfg.db_path)

    summary = run_digest_pipeline(cfg, db, demo=True, digest_date="2026-12-10")
    cards = db.get_cards_by_date("2026-12-10")
    all_links = [lnk["url"] for c in cards for lnk in c["links"]]

    assert summary.excluded_studio_count >= 2
    assert "https://multicastgames.com/news/butcher-hero-patch-0-8-4" not in all_links
    assert "https://x.com/idle_news_bot/status/2001001" not in all_links


def test_independent_review_of_studio_patch_kept(tmp_path: Path) -> None:
    """Независимый разбор официального патча студии должен сохраняться с указанием вклада автора."""
    cfg = _make_test_config(tmp_path)
    db = DigestDB(cfg.db_path)

    run_digest_pipeline(cfg, db, demo=True, digest_date="2026-12-10")
    cards = db.get_cards_by_date("2026-12-10")

    review_cards = [c for c in cards if c["discusses_official"]]
    assert len(review_cards) == 1
    card = review_cards[0]
    assert card["author_addition"] != ""
    assert any("youtube.com/watch?v=oWLP3MzjNSA" in lnk["url"] for lnk in card["links"])


def test_idempotent_rerun_no_duplicates(tmp_path: Path) -> None:
    """Повторный запуск без новых публикаций не создаёт дублей и фиксирует no_new_items."""
    cfg = _make_test_config(tmp_path)
    db = DigestDB(cfg.db_path)

    first = run_digest_pipeline(cfg, db, demo=True, digest_date="2026-12-10")
    assert first.overall_status == "ok"
    first_count = len(db.get_cards_by_date("2026-12-10"))
    assert first_count == 6  # 3 контрольных сценария + 3 сохранённых живых публикации

    second = run_digest_pipeline(cfg, db, demo=True, digest_date="2026-12-10")
    assert second.overall_status == "no_new_items"
    assert second.new_cards_count == 0
    assert len(db.get_cards_by_date("2026-12-10")) == first_count


def test_ai_quota_exhausted_preserves_data(tmp_path: Path) -> None:
    """При исчерпании квоты ИИ предыдущие данные сохраняются, а ошибка явно фиксируется."""
    cfg = _make_test_config(tmp_path)
    db = DigestDB(cfg.db_path)

    # Сначала успешно собираем выпуск
    run_digest_pipeline(cfg, db, demo=True, digest_date="2026-12-10")
    initial_cards = db.get_cards_by_date("2026-12-10")
    assert len(initial_cards) == 6

    # Затем приходит новый материал, но ИИ возвращает ошибку квоты
    class QuotaFailSummarizer(Summarizer):
        def summarize_cluster(self, cluster, digest_date):
            raise QuotaExceededError("429 RESOURCE_EXHAUSTED")

    new_item = RawItem(
        external_id="reddit_new_boss",
        platform="reddit",
        item_type="discussion",
        title="Butcher Hero new Vampire's Sanctum strategy",
        url="https://www.reddit.com/r/ButcherHero_HooknChew/comments/999999/strategy/",
        canonical_url="https://reddit.com/r/ButcherHero_HooknChew/comments/999999/strategy",
        author="u/Tester",
        published_at="2026-12-10T15:00:00Z",
        content="New Soul Graph route for Vampire's Sanctum.",
    )
    summary = run_digest_pipeline(
        cfg,
        db,
        digest_date="2026-12-10",
        collectors_override=[CollectorResult(source="reddit", mode="live", items=[new_item])],
        summarizer_override=QuotaFailSummarizer(cfg),
    )

    assert summary.overall_status == "partial_failure"
    assert summary.ai_quota_ok is False
    assert "429" in summary.ai_error
    # Предыдущие карточки не потеряны
    assert len(db.get_cards_by_date("2026-12-10")) == 6
    latest_run = db.get_latest_run()
    assert latest_run is not None
    assert latest_run["ai_quota_ok"] is False


def test_old_thread_with_new_comment_detected(tmp_path: Path) -> None:
    """Свежее сообщение в старой ветке должно вызывать повторное попадание в обработку."""
    cfg = _make_test_config(tmp_path)
    db = DigestDB(cfg.db_path)

    thread_v1 = RawItem(
        external_id="reddit_old_1",
        platform="reddit",
        item_type="discussion",
        title="Butcher Hero Hook'n'Chew early game guide",
        url="https://www.reddit.com/r/ButcherHero_HooknChew/comments/111/guide/",
        canonical_url="https://reddit.com/r/ButcherHero_HooknChew/comments/111/guide",
        author="u/OldPlayer",
        published_at="2026-12-01T10:00:00Z",
        content="Initial guide text.",
        comments=[
            CommentItem(
                author="u/C1",
                text="Nice guide",
                url="https://reddit.com/r/ButcherHero_HooknChew/comments/111/guide/c1",
                created_utc=1796000000.0,
            )
        ],
        last_comment_utc=1796000000.0,
    )
    s1 = run_digest_pipeline(
        cfg,
        db,
        digest_date="2026-12-10",
        collectors_override=[CollectorResult(source="reddit", mode="live", items=[thread_v1])],
    )
    assert s1.new_cards_count == 1

    # Появился новый комментарий в той же старой ветке
    thread_v2 = RawItem(
        external_id="reddit_old_1",
        platform="reddit",
        item_type="discussion",
        title="Butcher Hero Hook'n'Chew early game guide",
        url="https://www.reddit.com/r/ButcherHero_HooknChew/comments/111/guide/",
        canonical_url="https://reddit.com/r/ButcherHero_HooknChew/comments/111/guide",
        author="u/OldPlayer",
        published_at="2026-12-01T10:00:00Z",
        content="Initial guide text.",
        comments=[
            CommentItem(
                author="u/C2",
                text="After patch 0.8.4 Soul Graph node 2 is better for Meadowlands.",
                url="https://reddit.com/r/ButcherHero_HooknChew/comments/111/guide/c2",
                created_utc=1796950000.0,
            )
        ],
        last_comment_utc=1796950000.0,
    )
    s2 = run_digest_pipeline(
        cfg,
        db,
        digest_date="2026-12-10",
        collectors_override=[CollectorResult(source="reddit", mode="live", items=[thread_v2])],
    )
    assert s2.new_cards_count == 1
    cards = db.get_cards_by_date("2026-12-10")
    assert cards[0]["is_thread_update"] is True


def test_unrelated_same_name_game_excluded(tmp_path: Path) -> None:
    """Одноимённые игры (например, Dota 2 Pudge Butcher) должны отсеиваться."""
    cfg = _make_test_config(tmp_path)
    db = DigestDB(cfg.db_path)

    summary = run_digest_pipeline(cfg, db, demo=True, digest_date="2026-12-10")
    cards = db.get_cards_by_date("2026-12-10")
    titles = " ".join(c["headline"] for c in cards).lower()

    assert summary.excluded_unrelated_count >= 1
    assert "dota" not in titles
    assert "pudge" not in titles


def test_web_ui_renders_demo_digest(tmp_path: Path) -> None:
    """Веб-интерфейс корректно отдаёт страницу дайджеста и API здоровья."""
    cfg = _make_test_config(tmp_path)
    app = create_app(cfg, enable_scheduler=False)
    client = TestClient(app)

    run_resp = client.post("/api/run?demo=true")
    assert run_resp.status_code == 200
    assert run_resp.json()["new_cards_count"] == 6

    page_resp = client.get("/")
    assert page_resp.status_code == 200
    assert "Дайджест Butcher Hero" in page_resp.text
    assert "Только заголовок" in page_resp.text
    assert "Разбор патча студии" in page_resp.text
    assert "Сохранённые данные" in page_resp.text
    assert "https://i.ytimg.com/vi/oWLP3MzjNSA/hqdefault.jpg" in page_resp.text
    assert "Настроить исключения студии" in page_resp.text
    assert "Настроить ИИ-провайдера и модель" in page_resp.text


def test_ai_settings_endpoint_updates_without_leaking_key(tmp_path: Path) -> None:
    """Форма настроек ИИ обновляет провайдера и модель, не раскрывая API-ключ в HTML."""
    cfg = _make_test_config(tmp_path)
    cfg.base_dir = tmp_path
    (tmp_path / "config").mkdir(exist_ok=True)
    app = create_app(cfg, enable_scheduler=False)
    client = TestClient(app)

    resp = client.post(
        "/ai-settings",
        data={
            "digest_mode": "live",
            "ai_provider": "openrouter",
            "ai_model": "google/gemma-4-31b-it:free",
            "api_key": "sk-secret-test-key-123",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert cfg.ai_provider == "openrouter"
    assert cfg.openrouter_model == "google/gemma-4-31b-it:free"

    page = client.get("/")
    assert "sk-secret-test-key-123" not in page.text
    assert "ключ сохранён" in page.text
