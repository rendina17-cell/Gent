"""SQLite-backed response cache for lookup-parts results."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_local = threading.local()

_CACHE_FIELDS = (
    "make", "model", "serial", "engine_make", "engine_model", "kw_rating",
    "voltage", "phase", "hz", "year", "other_specs",
    "service_type", "repair_target", "parts_request",
)


def _db_path() -> Path:
    return Path(os.environ.get("DATA_DIR", ".")) / "cache.db"


def _get_conn() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        db = _db_path()
        db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lookups (
                cache_key  TEXT PRIMARY KEY,
                result     TEXT NOT NULL,
                created_at TEXT NOT NULL
            )"""
        )
        conn.commit()
        _local.conn = conn
    return conn


def make_key(fields: dict[str, Any]) -> str:
    canonical = {
        k: (fields.get(k) or "").strip().lower()
        for k in _CACHE_FIELDS
    }
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True).encode()
    ).hexdigest()


def get(cache_key: str) -> dict[str, Any] | None:
    row = _get_conn().execute(
        "SELECT result FROM lookups WHERE cache_key = ?", (cache_key,)
    ).fetchone()
    return json.loads(row[0]) if row else None


def put(cache_key: str, result: dict[str, Any]) -> None:
    conn = _get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO lookups (cache_key, result, created_at) VALUES (?, ?, ?)",
        (cache_key, json.dumps(result), datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
