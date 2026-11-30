"""Vercel Serverless Function entrypoint for Voice Khata FastAPI backend."""

import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Vercel Function filesystems are read-only outside /tmp.
os.environ.setdefault("DB_PATH", "/tmp/khata.db")

from fastapi.staticfiles import StaticFiles

from app.config import get_db_path
from app.db import get_db, init_db
from app.main import app
from app.services.seed import seed_demo_data


def _bootstrap_serverless_db() -> None:
    """Initialize SQLite schema in /tmp and seed sample khata on cold start."""
    db_path = get_db_path()
    init_db(db_path)
    seed_flag = os.getenv("VERCEL_SEED_ON_COLD_START", "true").strip().lower()
    if seed_flag in {"1", "true", "yes", "on"}:
        with get_db(db_path) as conn:
            seed_demo_data(conn, reset=False)


_bootstrap_serverless_db()

STATIC_DIR = ROOT_DIR / "frontend" / "public"
if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")

__all__ = ["app"]
