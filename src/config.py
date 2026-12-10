"""Configuration loading for Butcher Hero Digest."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


@dataclass
class AppConfig:
    base_dir: Path
    db_path: Path
    digest_mode: str
    ai_provider: str
    gemini_api_key: str
    gemini_model: str
    openrouter_api_key: str
    openrouter_model: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    host: str
    port: int
    studio_channels: dict[str, Any]
    sources: dict[str, Any]

    @classmethod
    def load(cls, base_dir: Path | None = None) -> "AppConfig":
        root = base_dir or BASE_DIR
        db_rel = os.getenv("DB_PATH", "data/digest.db")
        db_path = Path(db_rel)
        if not db_path.is_absolute():
            db_path = root / db_path

        return cls(
            base_dir=root,
            db_path=db_path,
            digest_mode=os.getenv("DIGEST_MODE", "demo").strip().lower(),
            ai_provider=os.getenv("AI_PROVIDER", "demo").strip().lower(),
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip(),
            openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
            openrouter_model=os.getenv(
                "OPENROUTER_MODEL", "google/gemma-4-31b-it:free"
            ).strip(),
            llm_base_url=os.getenv("LLM_BASE_URL", "").strip(),
            llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
            llm_model=os.getenv("LLM_MODEL", "qwen-turbo").strip(),
            host=os.getenv("HOST", "127.0.0.1").strip(),
            port=int(os.getenv("PORT", "8000")),
            studio_channels=load_yaml(root / "config" / "studio_channels.yaml"),
            sources=load_yaml(root / "config" / "sources.yaml"),
        )
