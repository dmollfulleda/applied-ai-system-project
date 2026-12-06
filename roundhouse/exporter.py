"""Export / import (FR-13) and the fixity gate on export (NFR-01).

JSON carries every catalogue table so a round trip loses nothing. CSV is a
flattened view for people. Transcribed values carry their label in every
format (FR-05): there is no unlabelled export path.
"""
from __future__ import annotations

import csv
import io
import json

from . import audit
from .auth import Actor, require
from .config import Config
from .db import CATALOGUE_TABLES
from .errors import Conflict
from .preservation import check_fixity


def _rows(conn, table: str) -> list[dict]:
    rows = [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY 1")]
    if table == "fields":
        for r in rows:
            if r["transcribed"]:
                r["label"] = "transcribed — not engineering-verified"
    return rows


def export_json(cfg: Config, conn, actor: Actor) -> dict:
    require(actor, "export")
    problems = check_fixity(cfg, conn, actor.name, actor.role)       # before every export
    if problems:
        raise Conflict("export blocked: fixity mismatch on " + ", ".join(p["archive_id"] for p in problems),
                       problems=problems)
    data = {"format": "roundhouse-export-v1", "exported_at": audit.now(),
            "tables": {t: _rows(conn, t) for t in CATALOGUE_TABLES},
            "audit": [dict(r) for r in conn.execute("SELECT * FROM audit ORDER BY id")]}
    audit.log(conn, actor.name, actor.role, "export", None, None, {"format": "json"})
    conn.commit()
    return data


def export_csv(cfg: Config, conn, actor: Actor, table: str = "fields") -> str:
    data = export_json(cfg, conn, actor)
    rows = data["audit"] if table == "audit" else data["tables"].get(table)
    if rows is None:
        raise Conflict(f"unknown table {table!r}")
    buf = io.StringIO()
    if rows:
        cols = list(rows[0].keys())
        if table == "fields" and "label" not in cols:
            cols.append("label")
        w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if v is None else v) for k, v in r.items()})
    return buf.getvalue()


def import_json(conn, data: dict) -> dict[str, int]:
    """Load an export into an EMPTY catalogue (e.g. a restored archive). Audit rows are not replayed."""
    if data.get("format") != "roundhouse-export-v1":
        raise Conflict("not a roundhouse export")
    if conn.execute("SELECT COUNT(*) c FROM items").fetchone()["c"]:
        raise Conflict("import needs an empty catalogue")
    counts = {}
    for table in CATALOGUE_TABLES:
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        n = 0
        for row in data["tables"].get(table, []):
            row = {k: v for k, v in row.items() if k in cols}
            conn.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
            n += 1
        counts[table] = n
    audit.log(conn, "system", "Admin", "catalogue_imported", None, None, counts)
    conn.commit()
    return counts
