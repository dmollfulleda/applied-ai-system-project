"""C10 Audit & Status Log. Append-only (enforced by DB triggers, see db.py)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(conn: sqlite3.Connection, actor: str, role: str, event: str,
        entity: str | None = None, entity_id: str | int | None = None,
        detail: dict | None = None, model_id: str | None = None,
        prompt_version: str | None = None) -> None:
    conn.execute(
        "INSERT INTO audit (ts, actor, role, event, entity, entity_id, detail, model_id, prompt_version)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (now(), actor, role, event, entity,
         None if entity_id is None else str(entity_id),
         json.dumps(detail, sort_keys=True) if detail is not None else None,
         model_id, prompt_version),
    )


def read(conn: sqlite3.Connection, limit: int = 1000) -> list[dict]:
    rows = conn.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]
