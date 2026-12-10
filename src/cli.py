"""CLI entry point for Butcher Hero Digest."""

from __future__ import annotations

import argparse
import sys

import uvicorn

from src.config import AppConfig
from src.pipeline.runner import run_digest_pipeline
from src.storage.db import DigestDB
from src.web.app import create_app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Butcher Hero Daily Digest CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run a single digest collection cycle")
    run_p.add_argument("--demo", action="store_true", help="Run on saved demo fixtures without API keys")
    run_p.add_argument("--live", action="store_true", help="Run live collection from open sources")
    run_p.add_argument("--date", type=str, default=None, help="Override digest date (YYYY-MM-DD)")

    serve_p = sub.add_parser("serve", help="Start FastAPI web server with daily 24h scheduler")
    serve_p.add_argument("--host", type=str, default=None)
    serve_p.add_argument("--port", type=int, default=None)

    args = parser.parse_args(argv)
    cfg = AppConfig.load()

    if args.command == "run":
        demo_flag: bool | None = None
        if args.demo:
            demo_flag = True
        elif args.live:
            demo_flag = False
        db = DigestDB(cfg.db_path)
        summary = run_digest_pipeline(cfg, db, demo=demo_flag, digest_date=args.date)
        print(
            f"[{summary.digest_date}] status={summary.overall_status} "
            f"new_cards={summary.new_cards_count} "
            f"excluded_studio={summary.excluded_studio_count} "
            f"excluded_unrelated={summary.excluded_unrelated_count} "
            f"ai_quota_ok={summary.ai_quota_ok}"
        )
        for s in summary.source_statuses:
            err = f" ({s.error_message})" if s.error_message else ""
            print(f"  - {s.source} [{s.mode}]: {s.status}, found={s.items_found}{err}")
        return 0

    if args.command == "serve":
        app = create_app(cfg, enable_scheduler=True)
        uvicorn.run(
            app,
            host=args.host or cfg.host,
            port=args.port or cfg.port,
        )
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
