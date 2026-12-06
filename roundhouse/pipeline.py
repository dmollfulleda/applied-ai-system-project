"""Orchestration of C1 -> C6: intake, preparation, rights gate (K1), extraction, rules (K2).

Failure policy (NFR-09): an extraction is stored all-or-nothing. If every retry
fails the item becomes EXTRACTION_FAILED with a reason and NO partial record
is written or published.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path

from . import audit, rules
from .catalogue import get_item, insert_field, recompute_item_state, set_state
from .config import EXTERNAL_PROCESSING_OK, RIGHTS_CLASSES, Config
from .db import next_archive_id
from .errors import BadRequest, Conflict, ExtractionError, NotFound, RightsBlocked, Unprocessable
from .extraction import Extractor
from .imageprep import IMAGE_EXT, prepare
from .preservation import safe_name, sha256_bytes, store_master


def intake(cfg: Config, conn: sqlite3.Connection, actor: str, role: str, data: bytes, filename: str,
           source_holder: str, collection: str, accession_no: str, rights_statement: str,
           rights_class: str, replaces: str | None = None) -> dict:
    """FR-01 + FR-02. Register, preserve the master, prepare a derivative, score legibility."""
    missing = [n for n, v in (("source_holder", source_holder), ("collection", collection),
                              ("accession_no", accession_no), ("rights_statement", rights_statement)) if not (v or "").strip()]
    if missing:
        raise BadRequest("missing required field(s): " + ", ".join(missing))
    if rights_class not in RIGHTS_CLASSES:
        raise BadRequest(f"rights_class must be one of {', '.join(RIGHTS_CLASSES)}")
    ext = Path(safe_name(filename)).suffix.lower()
    if ext not in IMAGE_EXT | {".pdf"}:
        raise Unprocessable(f"unsupported file type {ext!r}; use PNG, TIFF, JPEG or PDF")
    if not data:
        raise BadRequest("empty file")
    if replaces and not conn.execute("SELECT 1 FROM items WHERE archive_id=?", (replaces,)).fetchone():
        raise NotFound(f"replaces: no item {replaces}")

    digest = sha256_bytes(data)
    dup = conn.execute("SELECT archive_id FROM items WHERE sha256=?", (digest,)).fetchone()
    if dup:
        audit.log(conn, actor, role, "intake_duplicate_checksum", "item", dup["archive_id"], {"filename": filename})
        conn.commit()
        raise Conflict("an identical file is already held", archive_id=dup["archive_id"])

    archive_id = next_archive_id(conn)
    path, sha = store_master(cfg, archive_id, data, filename)
    conn.execute(
        "INSERT INTO items (archive_id,source_holder,collection,accession_no,rights_statement,rights_class,"
        "sha256,master_path,orig_filename,state,created_by,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (archive_id, source_holder.strip(), collection.strip(), accession_no.strip(), rights_statement.strip(),
         rights_class, sha, str(path), safe_name(filename), "REGISTERED", actor, audit.now()))
    audit.log(conn, actor, role, "item_registered", "item", archive_id,
              {"sha256": sha, "filename": safe_name(filename), "rights_class": rights_class})
    conn.commit()

    try:
        prep = prepare(cfg, path, archive_id)
    except Exception as e:  # unreadable / corrupt image
        set_state(conn, archive_id, "REJECTED", actor, role, f"could not prepare: {e}")
        conn.commit()
        raise Unprocessable(f"file could not be read as a drawing scan: {e}", archive_id=archive_id)

    new_state = "PREPARED" if prep.legibility >= cfg.legibility_threshold else "RESCAN_NEEDED"
    flags = list(prep.flags)
    if new_state == "RESCAN_NEEDED":
        flags.append("low_legibility")
    conn.execute(
        "UPDATE items SET derivative_path=?, legibility=?, ppi=?, phash=?, width=?, height=?, flags=? "
        "WHERE archive_id=?",
        (str(prep.derivative), prep.legibility, prep.ppi, prep.phash, prep.width, prep.height,
         json.dumps(flags), archive_id))
    set_state(conn, archive_id, new_state, actor, role,
              f"legibility {prep.legibility}" if new_state == "RESCAN_NEEDED" else None)
    audit.log(conn, "system", "System", "prepared", "item", archive_id,
              {"legibility": prep.legibility, "ppi": prep.ppi, "deskew_deg": prep.deskew_angle, "flags": flags})
    if replaces:
        rules._add_relation(conn, archive_id, replaces, "supersedes", "rescan / replacement scan")
    conn.commit()
    return get_item(conn, archive_id, include_fields=False)


def run_extraction(cfg: Config, conn: sqlite3.Connection, extractor: Extractor, archive_id: str,
                   actor: str, role: str, sleep=time.sleep) -> dict:
    """K1 gate, then up to max_retries attempts, then K2 rules. All-or-nothing."""
    item = conn.execute("SELECT * FROM items WHERE archive_id=?", (archive_id,)).fetchone()
    if not item:
        raise NotFound(f"no item {archive_id}")
    if item["locked"]:
        raise Conflict("item is locked after a fixity failure", archive_id=archive_id)
    if item["state"] not in ("PREPARED", "EXTRACTION_FAILED"):
        raise Conflict(f"item is {item['state']}; extraction needs PREPARED or EXTRACTION_FAILED")

    # K1: rights & privacy gate. Restricted/in-copyright items never leave the building.
    if item["rights_class"] not in EXTERNAL_PROCESSING_OK:
        audit.log(conn, actor, role, "rights_blocked", "item", archive_id, {"rights_class": item["rights_class"]})
        conn.commit()
        raise RightsBlocked("rights do not allow external processing; catalogue manually", archive_id=archive_id)

    last_err = "unknown"
    raw = None
    for attempt in range(1, cfg.max_retries + 1):
        try:
            raw = extractor.extract(Path(item["derivative_path"]))   # NFR-06: derivative only
            rules.validate_raw(raw)
            break
        except ExtractionError as e:
            last_err, raw = e.message, None
            audit.log(conn, "system", "System", "extraction_attempt_failed", "item", archive_id,
                      {"attempt": attempt, "error": last_err},
                      getattr(extractor, "model_id", None), getattr(extractor, "prompt_version", None))
            conn.commit()
            if attempt < cfg.max_retries:
                sleep(cfg.retry_backoff * (2 ** (attempt - 1)))
    if raw is None:
        set_state(conn, archive_id, "EXTRACTION_FAILED", "system", "System", last_err)
        conn.commit()
        return {"archive_id": archive_id, "state": "EXTRACTION_FAILED", "reason": last_err}

    model_id = raw.get("model_id") or getattr(extractor, "model_id", None)
    prompt_version = raw.get("prompt_version") or getattr(extractor, "prompt_version", None)
    try:
        auto_rejected = 0
        for f in raw["fields"]:
            chk = rules.check_field(cfg, f)
            fid = insert_field(conn, archive_id, chk, "ai", model_id, prompt_version)
            if chk["status"] == "rejected":
                auto_rejected += 1
                audit.log(conn, "system", "System", "field_auto_rejected", "field", fid,
                          {"name": chk["name"], "flags": chk["flags"]}, model_id, prompt_version)
        for x in raw.get("xrefs", []):
            if not isinstance(x, dict) or not x.get("raw") or not rules.valid_region(x.get("region")):
                continue  # a reference without a source region is dropped (NFR-02)
            ref_no, base = rules.normalize_xref(cfg, str(x["raw"]))
            r = x["region"]
            conn.execute(
                "INSERT INTO xrefs (archive_id,raw,ref_no,base_no,page,x,y,w,h,confidence) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (archive_id, str(x["raw"]), ref_no, base, int(r["page"]), r["x"], r["y"], r["w"], r["h"], x.get("confidence")))
        set_state(conn, archive_id, "EXTRACTED", "system", "System")
        audit.log(conn, "system", "System", "extracted", "item", archive_id,
                  {"fields": len(raw["fields"]), "auto_rejected": auto_rejected, "xrefs": len(raw.get("xrefs", []))},
                  model_id, prompt_version)
        rules.detect_relations(cfg, conn, archive_id)
        rules.refresh_wanted(cfg, conn)
        set_state(conn, archive_id, "IN_REVIEW", "system", "System")
        recompute_item_state(conn, archive_id, "system", "System")   # conflict flags may already make it NEEDS_INFO
        conn.commit()
    except Exception:
        conn.rollback()   # no partial record
        raise
    return get_item(conn, archive_id)
