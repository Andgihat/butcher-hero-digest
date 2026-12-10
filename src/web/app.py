"""FastAPI web application for Butcher Hero Digest."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
import threading
from urllib.parse import parse_qs

from apscheduler.schedulers.background import BackgroundScheduler
from dotenv import set_key
from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import yaml

from src.config import AppConfig
from src.pipeline.runner import run_digest_pipeline
from src.storage.db import DigestDB

WEB_DIR = Path(__file__).resolve().parent


def create_app(cfg: AppConfig | None = None, *, enable_scheduler: bool = True) -> FastAPI:
    config = cfg or AppConfig.load()
    db = DigestDB(config.db_path)
    scheduler = BackgroundScheduler()
    run_lock = threading.Lock()
    run_state = {"is_running": False, "stage": ""}

    def _run_in_background() -> None:
        if not run_lock.acquire(blocking=False):
            return
        run_state["is_running"] = True
        run_state["stage"] = "Запуск сбора..."
        try:
            run_digest_pipeline(
                config,
                db,
                progress_cb=lambda msg: run_state.__setitem__("stage", msg),
            )
        finally:
            run_state["is_running"] = False
            run_state["stage"] = ""
            run_lock.release()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if enable_scheduler:
            scheduler.add_job(
                lambda: run_digest_pipeline(config, db),
                trigger="interval",
                hours=24,
                id="daily_digest",
                replace_existing=True,
            )
            scheduler.start()
        try:
            yield
        finally:
            if scheduler.running:
                scheduler.shutdown(wait=False)

    app = FastAPI(title="Butcher Hero Digest", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")
    templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))

    def _active_model_name() -> str:
        if config.ai_provider == "openrouter":
            return config.openrouter_model
        if config.ai_provider == "gemini":
            return config.gemini_model
        if config.ai_provider == "openai_compatible":
            return config.llm_model
        return "demo"

    def _has_active_key() -> bool:
        if config.ai_provider == "openrouter":
            return bool(config.openrouter_api_key)
        if config.ai_provider == "gemini":
            return bool(config.gemini_api_key)
        if config.ai_provider == "openai_compatible":
            return bool(config.llm_api_key)
        return False

    @app.get("/", response_class=HTMLResponse)
    def index(
        request: Request,
        date: str | None = Query(default=None),
        item_type: str | None = Query(default=None),
    ):
        dates = db.get_available_dates()
        active_date = date or (dates[0]["date"] if dates else None)
        cards = db.get_cards_by_date(active_date) if active_date else []

        if item_type == "official_review":
            cards = [c for c in cards if c["discusses_official"]]
        elif item_type:
            cards = [c for c in cards if c["item_type"] == item_type]

        latest_run = db.get_latest_run()
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "cards": cards,
                "dates": dates,
                "active_date": active_date,
                "active_type": item_type or "",
                "latest_run": latest_run,
                "mode": config.digest_mode,
                "studio": config.studio_channels,
                "is_running": run_state["is_running"],
                "run_stage": run_state["stage"],
                "ai_provider": config.ai_provider,
                "ai_model": _active_model_name(),
                "ai_base_url": config.llm_base_url,
                "ai_has_key": _has_active_key(),
            },
        )

    @app.post("/studio-channels")
    async def update_studio_channels(request: Request):
        raw_body = (await request.body()).decode("utf-8", errors="ignore")
        form = parse_qs(raw_body, keep_blank_values=True)

        def _split(key: str) -> list[str]:
            val = (form.get(key) or [""])[0]
            return [x.strip() for x in val.replace("\n", ",").split(",") if x.strip()]

        updated = dict(config.studio_channels)
        updated["domains"] = _split("domains")
        updated.setdefault("reddit", {})["authors"] = _split("reddit_authors")
        updated.setdefault("youtube", {})["authors"] = _split("youtube_authors")
        updated.setdefault("x", {})["handles"] = _split("x_handles")
        updated.setdefault("steam", {})["publishers"] = _split("steam_publishers")

        cfg_file = config.base_dir / "config" / "studio_channels.yaml"
        cfg_file.write_text(
            yaml.safe_dump(updated, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        config.studio_channels = updated
        return RedirectResponse(url="/", status_code=303)

    @app.post("/ai-settings")
    async def update_ai_settings(request: Request):
        raw_body = (await request.body()).decode("utf-8", errors="ignore")
        form = parse_qs(raw_body, keep_blank_values=True)

        def _val(key: str, default: str = "") -> str:
            return ((form.get(key) or [default])[0]).strip()

        digest_mode = _val("digest_mode", config.digest_mode).lower()
        provider = _val("ai_provider", config.ai_provider).lower()
        model = _val("ai_model")
        base_url = _val("ai_base_url")
        api_key = _val("api_key")

        if digest_mode in ("demo", "live"):
            config.digest_mode = digest_mode
        if provider in ("demo", "openrouter", "gemini", "openai_compatible"):
            config.ai_provider = provider

        env_path = config.base_dir / ".env"
        if not env_path.exists():
            env_path.write_text("", encoding="utf-8")

        set_key(str(env_path), "DIGEST_MODE", config.digest_mode)
        set_key(str(env_path), "AI_PROVIDER", config.ai_provider)

        if config.ai_provider == "openrouter":
            if model:
                config.openrouter_model = model
                set_key(str(env_path), "OPENROUTER_MODEL", model)
            if api_key:
                config.openrouter_api_key = api_key
                set_key(str(env_path), "OPENROUTER_API_KEY", api_key)
        elif config.ai_provider == "gemini":
            if model:
                config.gemini_model = model
                set_key(str(env_path), "GEMINI_MODEL", model)
            if api_key:
                config.gemini_api_key = api_key
                set_key(str(env_path), "GEMINI_API_KEY", api_key)
        elif config.ai_provider == "openai_compatible":
            if model:
                config.llm_model = model
                set_key(str(env_path), "LLM_MODEL", model)
            if base_url:
                config.llm_base_url = base_url
                set_key(str(env_path), "LLM_BASE_URL", base_url)
            if api_key:
                config.llm_api_key = api_key
                set_key(str(env_path), "LLM_API_KEY", api_key)

        return RedirectResponse(url="/", status_code=303)

    @app.post("/api/run")
    def manual_run(demo: bool | None = Query(default=None)):
        summary = run_digest_pipeline(config, db, demo=demo)
        return JSONResponse(
            {
                "overall_status": summary.overall_status,
                "digest_date": summary.digest_date,
                "new_cards_count": summary.new_cards_count,
                "excluded_studio_count": summary.excluded_studio_count,
                "excluded_unrelated_count": summary.excluded_unrelated_count,
                "ai_quota_ok": summary.ai_quota_ok,
                "ai_error": summary.ai_error,
            }
        )

    @app.post("/run-now")
    def manual_run_form():
        if not run_state["is_running"]:
            threading.Thread(target=_run_in_background, daemon=True).start()
        return RedirectResponse(url="/", status_code=303)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "mode": config.digest_mode, "latest_run": db.get_latest_run()}

    return app
