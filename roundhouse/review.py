"""C7 Review Workbench logic (control K3; FR-09, NFR-02, NFR-03).

Every decision records actor, time and reason. A correction never overwrites:
it creates a NEW field row and points the old one at it (superseded_by).
A field with no source region cannot be verified (422).
"""
from __future__ import annotations

import json

from . import audit, rules
from .auth import Actor, require
from .catalogue import (ACCEPTED, REVIEW_ALWAYS, field_dict, get_item, insert_field, mark_packages_stale,
                        recompute_item_state, set_state)
from .config import EXTERNAL_PROCESSING_OK, Config
from .errors import BadRequest, Conflict, NotFound, Unprocessable

ACTIONS = ("accept", "correct", "reject", "needs_info")


def _field(conn, field_id: int):
    row = conn.execute("SELECT * FROM fields WHERE field_id=?", (field_id,)).fetchone()
    if not row:
        raise NotFound(f"no field {field_id}")
    return row


def _guard_item(conn, archive_id: str):
    item = conn.execute("SELECT state, locked FROM items WHERE archive_id=?", (archive_id,)).fetchone()
    if item["locked"]:
        raise Conflict("item is locked after a fixity failure", archive_id=archive_id)
    if item["state"] in ("REJECTED", "RESCAN_NEEDED", "REGISTERED", "PREPARED", "EXTRACTION_FAILED"):
        raise Conflict(f"item is {item['state']}; nothing to review", archive_id=archive_id)


def review_field(cfg: Config, conn, actor: Actor, field_id: int, action: str,
                 new_value: str | None = None, reason: str | None = None,
                 region: dict | None = None) -> dict:
    require(actor, "review")
    if action not in ACTIONS:
        raise BadRequest(f"action must be one of {', '.join(ACTIONS)}")
    f = _field(conn, field_id)
    _guard_item(conn, f["archive_id"])
    if f["superseded_by"] is not None:
        raise Conflict("this field was already superseded by a correction")
    if action != "accept" and not (reason or "").strip():
        raise BadRequest("a reason is required to correct, reject or mark needs-info")
    ts = audit.now()
    old_value = f["value"]
    result_id = field_id

    if action == "accept":
        if f["x"] is None:
            raise Unprocessable("field has no source region and cannot be verified (NFR-02)")
        if f["status"] == "rejected":
            raise Conflict("a rejected field cannot be accepted; correct it instead")
        conn.execute("UPDATE fields SET status='verified' WHERE field_id=?", (field_id,))
    elif action == "reject":
        conn.execute("UPDATE fields SET status='rejected' WHERE field_id=?", (field_id,))
    elif action == "needs_info":
        conn.execute("UPDATE fields SET status='needs-info' WHERE field_id=?", (field_id,))
    else:  # correct -> new row
        if not (new_value or "").strip():
            raise BadRequest("new_value is required to correct a field")
        reg = region if region is not None else (
            {"page": f["page"], "x": f["x"], "y": f["y"], "w": f["w"], "h": f["h"]} if f["x"] is not None else None)
        if not rules.valid_region(reg):
            raise Unprocessable("a corrected value still needs a source region (NFR-02)")
        chk = rules.check_field(cfg, {"name": f["name"], "value": new_value, "region": reg, "confidence": 1.0})
        if f["name"] == "drawing_no" and "drawing_no_format" in chk["flags"]:
            raise Unprocessable("drawing number does not match this collection's number profile")
        chk["status"] = "corrected"
        chk["flags"] = [x for x in chk["flags"] if x != "low_confidence"] + ["curator_corrected"]
        chk["confidence"] = None
        new_id = insert_field(conn, f["archive_id"], chk, "curator", f["model_id"], f["prompt_version"])
        conn.execute("UPDATE fields SET status='rejected', superseded_by=? WHERE field_id=?", (new_id, field_id))
        result_id = new_id
    conn.execute(
        "INSERT INTO review_actions (field_id,action,old_value,new_value,reason,actor,ts) VALUES (?,?,?,?,?,?,?)",
        (field_id, action, old_value, new_value if action == "correct" else None, reason, actor.name, ts))
    audit.log(conn, actor.name, actor.role, "field_review", "field", field_id,
              {"action": action, "old": old_value, "new": new_value, "reason": reason, "result_field": result_id})
    if f["name"] in ("drawing_no", "revision", "locomotive_class"):
        rules.detect_relations(cfg, conn, f["archive_id"], actor.name)
    rules.refresh_wanted(cfg, conn)
    state = recompute_item_state(conn, f["archive_id"], actor.name, actor.role)
    conn.commit()
    return {"field": field_dict(_field(conn, result_id)), "item_state": state}


def add_field(cfg: Config, conn, actor: Actor, archive_id: str, name: str, value: str,
              region: dict, reason: str) -> dict:
    """Curator transcribes a value the model missed, or catalogues a rights-blocked sheet by hand (K1)."""
    require(actor, "review")
    item = conn.execute("SELECT state, rights_class, locked FROM items WHERE archive_id=?", (archive_id,)).fetchone()
    if not item:
        raise NotFound(f"no item {archive_id}")
    if item["state"] == "PREPARED" and item["rights_class"] not in EXTERNAL_PROCESSING_OK and not item["locked"]:
        # manual path for restricted / in-copyright sheets: never sent to a model
        set_state(conn, archive_id, "EXTRACTED", actor.name, actor.role, "manual cataloguing (rights-blocked)")
        set_state(conn, archive_id, "IN_REVIEW", actor.name, actor.role)
    _guard_item(conn, archive_id)
    if name not in rules.ALLOWED_FIELDS:
        raise BadRequest("unknown field name")
    if not (reason or "").strip():
        raise BadRequest("a reason is required")
    if not rules.valid_region(region):
        raise Unprocessable("a value needs a source region (NFR-02)")
    chk = rules.check_field(cfg, {"name": name, "value": value, "region": region, "confidence": 1.0})
    if name == "drawing_no" and "drawing_no_format" in chk["flags"]:
        raise Unprocessable("drawing number does not match this collection's number profile")
    chk["status"] = "corrected"
    chk["confidence"] = None
    chk["flags"] = [x for x in chk["flags"] if x != "low_confidence"] + ["curator_added"]
    fid = insert_field(conn, archive_id, chk, "curator")
    conn.execute("INSERT INTO review_actions (field_id,action,old_value,new_value,reason,actor,ts) VALUES (?,?,?,?,?,?,?)",
                 (fid, "add", None, value, reason, actor.name, audit.now()))
    audit.log(conn, actor.name, actor.role, "field_added", "field", fid, {"name": name, "value": value, "reason": reason})
    rules.detect_relations(cfg, conn, archive_id, actor.name)
    rules.refresh_wanted(cfg, conn)
    state = recompute_item_state(conn, archive_id, actor.name, actor.role)
    conn.commit()
    return {"field": field_dict(_field(conn, fid)), "item_state": state}


def review_relation(cfg: Config, conn, actor: Actor, rel_id: int, accept: bool, reason: str = "") -> dict:
    """FR-06: proposed duplicate/supersedes links take effect only after a curator accepts them."""
    require(actor, "relation_review")
    rel = conn.execute("SELECT * FROM relations WHERE rel_id=?", (rel_id,)).fetchone()
    if not rel:
        raise NotFound(f"no relation {rel_id}")
    conn.execute("UPDATE relations SET status=? WHERE rel_id=?", ("verified" if accept else "rejected", rel_id))
    audit.log(conn, actor.name, actor.role, "relation_review", "relation", rel_id,
              {"accept": accept, "type": rel["type"], "from": rel["from_id"], "to": rel["to_id"], "reason": reason})
    if accept and rel["type"] == "supersedes":
        mark_packages_stale(conn, rel["to_id"], actor.name, actor.role, f"superseded by {rel['from_id']}")
    conn.commit()
    return dict(conn.execute("SELECT * FROM relations WHERE rel_id=?", (rel_id,)).fetchone())


def review_queue(conn, actor: Actor, include_all: bool = False, flag: str | None = None,
                 max_confidence: float | None = None) -> list[dict]:
    """Fields awaiting a decision, lowest confidence first. Transcribed rows only if flagged or asked for."""
    require(actor, "queue")
    out = []
    rows = conn.execute(
        "SELECT f.*, i.state AS item_state FROM fields f JOIN items i ON i.archive_id=f.archive_id "
        "WHERE f.status IN ('candidate','needs-info') AND f.superseded_by IS NULL AND i.locked=0 "
        "AND i.state IN ('IN_REVIEW','NEEDS_INFO') ORDER BY COALESCE(f.confidence, 0), f.field_id").fetchall()
    for r in rows:
        flags = json.loads(r["flags"])
        if not include_all and r["name"] not in REVIEW_ALWAYS and not [x for x in flags if x != "transcribed"]:
            continue
        if flag and flag not in flags:
            continue
        if max_confidence is not None and (r["confidence"] or 0) > max_confidence:
            continue
        d = field_dict(r)
        d["crop_url"] = f"/fields/{r['field_id']}/crop"
        d["item_state"] = r["item_state"]
        out.append(d)
    return out


def reject_item(conn, actor: Actor, archive_id: str, reason: str) -> dict:
    """Curator disposes of a sheet that is not a drawing, is out of scope, or is a bad duplicate.
    The master is never deleted (preservation); the item just leaves search, packages and the held list."""
    require(actor, "review")
    if not (reason or "").strip():
        raise BadRequest("a reason is required")
    item = conn.execute("SELECT state, locked FROM items WHERE archive_id=?", (archive_id,)).fetchone()
    if not item:
        raise NotFound(f"no item {archive_id}")
    if item["locked"]:
        raise Conflict("item is locked after a fixity failure", archive_id=archive_id)
    set_state(conn, archive_id, "REJECTED", actor.name, actor.role, reason.strip())
    mark_packages_stale(conn, archive_id, actor.name, actor.role, f"item rejected: {reason.strip()}")
    conn.commit()
    return get_item(conn, archive_id, include_fields=False)
