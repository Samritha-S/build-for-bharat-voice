"""Vercel Serverless Function entrypoint for Voice Khata FastAPI backend."""

import mimetypes
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from fastapi.staticfiles import StaticFiles

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
FRONTEND_PUBLIC_DIR = ROOT_DIR / "frontend" / "public"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Vercel Function filesystems are read-only outside /tmp.
os.environ.setdefault("DB_PATH", "/tmp/khata.db")

mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/manifest+json", ".webmanifest")

from app.config import get_db_path, is_production
from app.db import get_db, init_db
from app.main import app
from app.services.auth import ensure_bootstrap_accounts
from app.services.seed import seed_demo_data


def _bootstrap_serverless_db() -> None:
    """Initialize SQLite schema in /tmp; bootstrap configured accounts and demo seed."""
    db_path = get_db_path()
    init_db(db_path)
    seed_flag = os.getenv("VERCEL_SEED_ON_COLD_START", "false").strip().lower()
    on_vercel = bool(os.getenv("VERCEL", "").strip())
    with get_db(db_path) as conn:
        ensure_bootstrap_accounts(conn)
        if on_vercel:
            demo_username = os.getenv("BOOTSTRAP_SHOP_USERNAME", "demo_shop").strip() or "demo_shop"
            demo_shop_name = os.getenv("BOOTSTRAP_SHOP_NAME", "Demo Kirana").strip() or "Demo Kirana"
            demo_row = conn.execute(
                "SELECT shop_id FROM users WHERE lower(username) = lower(?) LIMIT 1",
                (demo_username,),
            ).fetchone()
            if demo_row is not None:
                seed_demo_data(conn, shop_id=int(demo_row["shop_id"]), reset=False)
            else:
                now_str = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                conn.execute(
                    "INSERT OR IGNORE INTO shops (id, name, created_at) VALUES (1, ?, ?)",
                    (demo_shop_name, now_str),
                )
                seed_demo_data(conn, shop_id=1, reset=False)
        elif not is_production() and seed_flag in {"1", "true", "yes", "on"}:
            now_str = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn.execute(
                "INSERT OR IGNORE INTO shops (id, name, created_at) VALUES (1, 'Demo Kirana', ?)",
                (now_str,),
            )
            seed_demo_data(conn, shop_id=1, reset=False)


_bootstrap_serverless_db()

if FRONTEND_PUBLIC_DIR.is_dir():
    app.mount(
        "/",
        StaticFiles(directory=str(FRONTEND_PUBLIC_DIR), html=True),
        name="frontend",
    )

__all__ = ["app"]
