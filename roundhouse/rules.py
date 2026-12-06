"""C5 Rules & Consistency Checker (control K2; FR-06, FR-07, FR-08, NFR-02, NFR-05).

Deterministic. Takes raw extractor output and decides, per field, what the
system is allowed to store: a candidate, a needs-info item, or an automatic
rejection (e.g. a value with no source region can never be verified).
Then it proposes duplicate / supersedes links and keeps the wanted list current.
Nothing here ever marks anything verified; only a curator can (K3).
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime

from . import audit
from .catalogue import ACCEPTED, REVIEW_ALWAYS, recompute_item_state  # noqa: F401  (re-exported)
from .config import Config
from .errors import ExtractionError
from .extraction import ASSEMBLIES, DRAWING_TYPES
from .imageprep import hamming

ALLOWED_FIELDS = ("drawing_no", "title", "railroad_works", "locomotive_class", "date", "revision",
                  "scale", "drawn_by", "checked_by", "drawing_type", "assembly", "part_row", "dimension")
TRANSCRIBED_FIELDS = ("part_row", "dimension")          # FR-05: never engineering-verified
TRANSCRIBED_LABEL = "transcribed — not engineering-verified"
DASHES = "‐‑‒–—−"


# ----------------------------------------------------------------- normalizers
def normalize_drawing_no(raw: str) -> str:
    s = (raw or "").upper().strip()
    for d in DASHES:
        s = s.replace(d, "-")
    s = re.sub(r"\s*-\s*", "-", s)
    return re.sub(r"\s+", "", s)


def parse_drawing_no(cfg: Config, raw: str) -> dict | None:
    """Return {'full','base','rev'} if raw matches the collection's number profile."""
    s = normalize_drawing_no(raw)
    m = re.match(cfg.number_profile, s)
    if not m:
        return None
    base = f"{m.group('prefix')}-{m.group('num')}"
    return {"full": s, "base": base, "rev": m.groupdict().get("rev")}


def parse_date(cfg: Config, raw: str) -> str | None:
    s = (raw or "").strip().upper()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d %b %Y", "%b %d %Y", "%b %d, %Y", "%d.%m.%Y", "%Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _norm_enum(value: str, vocab: tuple[str, ...]) -> str:
    v = re.sub(r"[\s\-]+", "_", (value or "").strip().lower())
    return v


def valid_region(r) -> bool:
    if not isinstance(r, dict):
        return False
    try:
        page, x, y, w, h = int(r["page"]), float(r["x"]), float(r["y"]), float(r["w"]), float(r["h"])
    except (KeyError, TypeError, ValueError):
        return False
    return page >= 1 and 0 <= x <= 1 and 0 <= y <= 1 and w > 0 and h > 0 and x + w <= 1.0001 and y + h <= 1.0001


# ------------------------------------------------------------------- structure
def validate_raw(raw) -> None:
    """Structural JSON check. A failure counts as a failed attempt (NFR-09)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("fields"), list):
        raise ExtractionError("extractor output must be an object with a 'fields' list")
    for f in raw["fields"]:
        if not isinstance(f, dict) or not isinstance(f.get("name"), str) or "value" not in f:
            raise ExtractionError("each field needs a string 'name' and a 'value'")
    if not isinstance(raw.get("xrefs", []), list):
        raise ExtractionError("'xrefs' must be a list")


# ------------------------------------------------------------------ field check
def check_field(cfg: Config, f: dict) -> dict:
    """Return a storable field dict: name, value, raw_value, region, confidence, status, flags."""
    name = f["name"]
    raw_value = "" if f.get("value") is None else str(f["value"]).strip()
    value = raw_value
    flags: list[str] = []
    status = "candidate"
    region = f.get("region")
    conf = f.get("confidence")
    try:
        conf = None if conf is None else float(conf)
    except (TypeError, ValueError):
        conf = None

    if name not in ALLOWED_FIELDS:
        status, flags = "rejected", ["unknown_field"]
    elif not valid_region(region):
        # NFR-02: no region, no verification. Reject automatically and log.
        status, flags, region = "rejected", ["no_region"], None
    elif raw_value.lower() in ("", "illegible"):
        status, flags = "needs-info", ["illegible"]
    else:
        if name == "drawing_no":
            p = parse_drawing_no(cfg, raw_value)
            if p:
                value = p["full"]
                if p["rev"]:
                    flags.append("revision_letter_detected")
            else:
                value = normalize_drawing_no(raw_value)
                flags.append("drawing_no_format")
        elif name == "revision":
            value = raw_value.upper().strip(" .")
            if not re.match(r"^([A-Z]{1,2}|-)$", value):
                flags.append("revision_format")
        elif name == "date":
            iso = parse_date(cfg, raw_value)
            if iso is None:
                flags.append("date_unparsable")
            else:
                value = iso
                y = int(iso[:4])
                if y < cfg.date_min_year or y > datetime.now().year:
                    flags.append("date_implausible")
        elif name == "locomotive_class":
            value = raw_value.upper().strip()
        elif name == "assembly":
            value = _norm_enum(raw_value, ASSEMBLIES)
            if value not in ASSEMBLIES:
                flags.append("assembly_unknown")
        elif name == "drawing_type":
            value = _norm_enum(raw_value, DRAWING_TYPES)
            if value not in DRAWING_TYPES:
                flags.append("drawing_type_unknown")
        if conf is None or conf < cfg.confidence_threshold:
            flags.append("low_confidence")

    if name in TRANSCRIBED_FIELDS:
        flags.append("transcribed")
    out = {"name": name, "value": value, "raw_value": raw_value, "confidence": conf,
           "status": status, "flags": flags, "transcribed": int(name in TRANSCRIBED_FIELDS)}
    out.update({k: None for k in ("page", "x", "y", "w", "h")})
    if region:
        out.update(page=int(region["page"]), x=float(region["x"]), y=float(region["y"]),
                   w=float(region["w"]), h=float(region["h"]))
    return out


def normalize_xref(cfg: Config, raw: str) -> tuple[str, str]:
    p = parse_drawing_no(cfg, raw)
    if p:
        return p["full"], p["base"]
    n = normalize_drawing_no(raw)
    return n, n


# --------------------------------------------------------- relations & conflicts
def _active_field(conn, archive_id: str, name: str):
    return conn.execute(
        "SELECT * FROM fields WHERE archive_id=? AND name=? AND superseded_by IS NULL "
        "AND status != 'rejected' ORDER BY field_id DESC LIMIT 1", (archive_id, name)).fetchone()


def item_identity(cfg: Config, conn, archive_id: str) -> dict | None:
    """base number + revision for an item, from its active drawing_no / revision fields."""
    dn = _active_field(conn, archive_id, "drawing_no")
    if not dn:
        return None
    p = parse_drawing_no(cfg, dn["value"])
    if not p:
        return None
    rv = _active_field(conn, archive_id, "revision")
    rev = p["rev"] or (rv["value"] if rv and rv["value"] not in ("", "-") else None)
    return {"base": p["base"], "rev": rev, "field_id": dn["field_id"]}


def _set_needs_info(conn, field_id: int, flag: str) -> bool:
    """Raise a conflict on a field. A field a curator already approved is REOPENED, because a conflict
    found later must not be hidden behind an earlier decision. If the same flag is already on the
    field, a curator has seen it, so it is not reopened again (no endless loop). Returns True if changed."""
    row = conn.execute("SELECT status, flags FROM fields WHERE field_id=?", (field_id,)).fetchone()
    flags = json.loads(row["flags"])
    if flag in flags:
        return False
    flags.append(flag)
    status = "needs-info" if row["status"] in ("candidate", "verified", "corrected") else row["status"]
    conn.execute("UPDATE fields SET flags=?, status=? WHERE field_id=?", (json.dumps(flags), status, field_id))
    return True


def _add_relation(conn, frm: str, to: str, typ: str, reason: str) -> bool:
    try:
        conn.execute("INSERT INTO relations (from_id,to_id,type,status,reason,created_at) VALUES (?,?,?,?,?,?)",
                     (frm, to, typ, "candidate", reason, audit.now()))
        return True
    except sqlite3.IntegrityError:
        return False


def detect_relations(cfg: Config, conn, archive_id: str, actor: str = "system") -> list[dict]:
    """FR-06 / FR-08. Propose links and surface conflicts. Never merges anything."""
    me = item_identity(cfg, conn, archive_id)
    if not me:
        return []
    mine = conn.execute("SELECT phash FROM items WHERE archive_id=?", (archive_id,)).fetchone()
    events = []
    reopened: set[str] = set()
    others = conn.execute(
        "SELECT i.archive_id, i.phash FROM items i WHERE i.archive_id != ? AND i.state NOT IN "
        "('REJECTED','RESCAN_NEEDED') AND i.locked = 0", (archive_id,)).fetchall()
    for o in others:
        oi = item_identity(cfg, conn, o["archive_id"])
        if not oi or oi["base"] != me["base"]:
            continue
        if (oi["rev"] or None) == (me["rev"] or None):
            dist = hamming(mine["phash"], o["phash"]) if mine["phash"] and o["phash"] else 99
            if dist <= cfg.phash_max_distance:
                if _add_relation(conn, archive_id, o["archive_id"], "duplicate_of", f"phash distance {dist}"):
                    events.append({"type": "duplicate_of", "from": archive_id, "to": o["archive_id"]})
                a, b = _active_field(conn, archive_id, "locomotive_class"), _active_field(conn, o["archive_id"], "locomotive_class")
                if a and b and a["value"] != b["value"]:
                    for fid, aid in ((a["field_id"], archive_id), (b["field_id"], o["archive_id"])):
                        if _set_needs_info(conn, fid, "class_conflict"):
                            reopened.add(aid)
                    events.append({"type": "class_conflict", "items": [archive_id, o["archive_id"]]})
            else:
                # same number and revision but the images differ: cannot both be right
                for fid, aid in ((me["field_id"], archive_id), (oi["field_id"], o["archive_id"])):
                    if _set_needs_info(conn, fid, "same_number_revision_different_image"):
                        reopened.add(aid)
                events.append({"type": "number_conflict", "items": [archive_id, o["archive_id"]]})
        elif me["rev"] and oi["rev"]:
            newer, older = (archive_id, o["archive_id"]) if me["rev"] > oi["rev"] else (o["archive_id"], archive_id)
            if _add_relation(conn, newer, older, "supersedes", f"revision {max(me['rev'], oi['rev'])} over {min(me['rev'], oi['rev'])}"):
                events.append({"type": "supersedes", "from": newer, "to": older})
    for e in events:
        audit.log(conn, actor, "System", "relation_proposed", "item", archive_id, e)
    for aid in sorted(reopened):                     # items whose approved fields were reopened change state
        recompute_item_state(conn, aid, actor, "System")
    return events


def held_bases(cfg: Config, conn) -> set[str]:
    held = set()
    for r in conn.execute(
            "SELECT f.value FROM fields f JOIN items i ON i.archive_id=f.archive_id "
            "WHERE f.name='drawing_no' AND f.superseded_by IS NULL AND f.status != 'rejected' "
            "AND i.state NOT IN ('REJECTED','RESCAN_NEEDED')").fetchall():
        p = parse_drawing_no(cfg, r["value"])
        if p:
            held.add(p["base"])
    return held


def refresh_wanted(cfg: Config, conn) -> None:
    """FR-07: referenced-but-not-held drawings go on the wanted list; arrivals close entries."""
    held = held_bases(cfg, conn)
    referenced = {r["base_no"] for r in conn.execute("SELECT DISTINCT base_no FROM xrefs WHERE status != 'rejected'")}
    for base in sorted(referenced - held):
        conn.execute("INSERT OR IGNORE INTO wanted (drawing_no, status, first_seen) VALUES (?,?,?)",
                     (base, "open", audit.now()))
    for w in conn.execute("SELECT drawing_no, status FROM wanted").fetchall():
        if w["drawing_no"] in held and w["status"] in ("open", "requested"):
            conn.execute("UPDATE wanted SET status='received' WHERE drawing_no=?", (w["drawing_no"],))
