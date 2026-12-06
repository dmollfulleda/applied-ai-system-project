"""C6 Catalogue Store helpers: item state machine and field serialization.

Three separate statuses exist on purpose (Section 7.4):
  item.state                 - where the sheet is in the pipeline (Figure 3)
  field.status               - review status of one value (NFR-03)
  field.engineering_status   - fitness for use; only the Engineer role changes it (K5)
so "verified as transcribed" can never be read as "approved for fabrication".
"""
from __future__ import annotations

import json
import sqlite3

from . import audit
from .errors import Conflict, NotFound

TRANSITIONS: dict[str, set[str]] = {
    "REGISTERED": {"PREPARED", "RESCAN_NEEDED", "REJECTED"},
    "PREPARED": {"EXTRACTED", "EXTRACTION_FAILED", "REJECTED"},
    "RESCAN_NEEDED": {"REJECTED"},
    "EXTRACTION_FAILED": {"EXTRACTED", "EXTRACTION_FAILED", "REJECTED"},
    "EXTRACTED": {"IN_REVIEW"},
    "IN_REVIEW": {"VERIFIED", "NEEDS_INFO", "REJECTED", "IN_REVIEW"},
    "NEEDS_INFO": {"IN_REVIEW", "REJECTED", "NEEDS_INFO"},
    "VERIFIED": {"RELEASED", "IN_REVIEW", "NEEDS_INFO", "VERIFIED", "REJECTED"},
    "RELEASED": {"IN_REVIEW", "NEEDS_INFO", "RELEASED", "REJECTED"},
    "REJECTED": set(),
}
SEARCHABLE_STATES = ("VERIFIED", "RELEASED")

# Fields a curator must decide before a sheet counts as reviewed; statuses that mean "curator-approved".
REVIEW_ALWAYS = ("drawing_no", "title", "railroad_works", "locomotive_class", "date", "revision",
                 "scale", "drawn_by", "checked_by", "drawing_type", "assembly")
ACCEPTED = ("verified", "corrected")


def set_state(conn: sqlite3.Connection, archive_id: str, new: str, actor: str, role: str,
              reason: str | None = None) -> None:
    row = conn.execute("SELECT state FROM items WHERE archive_id=?", (archive_id,)).fetchone()
    if not row:
        raise NotFound(f"no item {archive_id}")
    old = row["state"]
    if new not in TRANSITIONS.get(old, set()):
        raise Conflict(f"illegal state change {old} -> {new}", archive_id=archive_id)
    conn.execute("UPDATE items SET state=?, fail_reason=? WHERE archive_id=?",
                 (new, reason if new in ("EXTRACTION_FAILED", "REJECTED", "RESCAN_NEEDED") else None, archive_id))
    if old != new:
        audit.log(conn, actor, role, "state_change", "item", archive_id,
                  {"from": old, "to": new, "reason": reason})


def region_of(row) -> dict | None:
    if row["x"] is None:
        return None
    return {"page": row["page"], "x": row["x"], "y": row["y"], "w": row["w"], "h": row["h"]}


def field_dict(row) -> dict:
    d = {
        "field_id": row["field_id"], "archive_id": row["archive_id"], "name": row["name"],
        "value": row["value"], "raw_value": row["raw_value"], "region": region_of(row),
        "confidence": row["confidence"], "status": row["status"], "origin": row["origin"],
        "model_id": row["model_id"], "prompt_version": row["prompt_version"],
        "flags": json.loads(row["flags"]), "engineering_status": row["engineering_status"],
        "superseded_by": row["superseded_by"],
    }
    if row["transcribed"]:
        d["label"] = "transcribed — not engineering-verified"   # FR-05: on every export path
    if row["status"] in ("candidate", "needs-info"):
        d["label_review"] = "CANDIDATE — not reviewed"
    return d


def insert_field(conn, archive_id: str, f: dict, origin: str, model_id=None, prompt_version=None) -> int:
    cur = conn.execute(
        "INSERT INTO fields (archive_id,name,value,raw_value,page,x,y,w,h,confidence,status,origin,"
        "model_id,prompt_version,flags,transcribed,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (archive_id, f["name"], f["value"], f.get("raw_value"), f.get("page"), f.get("x"), f.get("y"),
         f.get("w"), f.get("h"), f.get("confidence"), f["status"], origin, model_id, prompt_version,
         json.dumps(f.get("flags", [])), f.get("transcribed", 0), audit.now()))
    return cur.lastrowid


def get_item(conn, archive_id: str, include_fields: bool = True) -> dict:
    row = conn.execute("SELECT * FROM items WHERE archive_id=?", (archive_id,)).fetchone()
    if not row:
        raise NotFound(f"no item {archive_id}")
    d = {k: row[k] for k in row.keys() if k not in ("master_path", "derivative_path")}
    d["flags"] = json.loads(row["flags"])
    d["locked"] = bool(row["locked"])
    if include_fields:
        d["fields"] = [field_dict(r) for r in conn.execute(
            "SELECT * FROM fields WHERE archive_id=? ORDER BY field_id", (archive_id,))]
        d["relations"] = [dict(r) for r in conn.execute(
            "SELECT * FROM relations WHERE from_id=? OR to_id=?", (archive_id, archive_id))]
    return d


def list_items(conn, state: str | None = None) -> list[dict]:
    q, args = "SELECT archive_id FROM items", []
    if state:
        q += " WHERE state=?"
        args.append(state)
    q += " ORDER BY archive_id"
    return [get_item(conn, r["archive_id"], include_fields=False) for r in conn.execute(q, args)]


def mark_packages_stale(conn, archive_id: str, actor: str, role: str, why: str) -> list[int]:
    """A listed sheet changed: draft and released packages containing it need a fresh look."""
    stale = []
    for p in conn.execute("SELECT package_id, lines FROM packages WHERE state IN ('draft','released')").fetchall():
        if any(l["archive_id"] == archive_id for l in json.loads(p["lines"])):
            conn.execute("UPDATE packages SET state='stale' WHERE package_id=?", (p["package_id"],))
            audit.log(conn, actor, role, "package_stale", "package", p["package_id"],
                      {"archive_id": archive_id, "why": why})
            stale.append(p["package_id"])
    return stale


def recompute_item_state(conn, archive_id: str, actor: str, role: str) -> str:
    """Item is VERIFIED only when no title-block field is still open and drawing_no is approved."""
    cur = conn.execute("SELECT state FROM items WHERE archive_id=?", (archive_id,)).fetchone()["state"]
    if cur not in ("IN_REVIEW", "NEEDS_INFO", "VERIFIED", "RELEASED"):
        return cur
    rows = conn.execute(
        "SELECT name, status FROM fields WHERE archive_id=? AND superseded_by IS NULL", (archive_id,)).fetchall()
    gated = [r for r in rows if r["name"] in REVIEW_ALWAYS]
    if any(r["status"] == "needs-info" for r in gated):
        new = "NEEDS_INFO"
    elif any(r["status"] == "candidate" for r in gated):
        new = "IN_REVIEW"
    elif any(r["name"] == "drawing_no" and r["status"] in ACCEPTED for r in gated):
        new = "VERIFIED"
    else:
        new = "IN_REVIEW"
    if cur == "RELEASED" and new == "VERIFIED":
        return cur                                   # still approved; stays released
    if new != cur:
        set_state(conn, archive_id, new, actor, role)
        if cur in ("VERIFIED", "RELEASED") and new != "VERIFIED":
            mark_packages_stale(conn, archive_id, actor, role, "item reopened for review")
    return new
