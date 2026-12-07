"""C12 Locomotive facts layer: a data bank for knowledge about steam locomotives that is at risk of being lost
(where they are, what wheel arrangement they have, who built them, whether they survive).

Same principle as drawings: a fact is a CANDIDATE until a curator verifies it. Every fact needs a source (a web
page URL or an archive item) and an as-of date, because locations and status change. Corrections create a new
row; nothing is overwritten. Sensitive facts (for example the storage place of a privately owned engine) are
shown only to Curator, Engineer and Admin. Nothing here sets engineering status (K5).
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

from . import audit
from .auth import Actor, require
from .errors import BadRequest, Conflict, NotFound, Unprocessable

CATEGORIES = ("locomotive", "ocean_liner", "other")
COMMON_TYPES = ("builder", "build_year", "owner", "status", "location", "note")
FACT_TYPES_BY_CATEGORY = {
    "locomotive": ("wheel_arrangement", *COMMON_TYPES),
    "ocean_liner": ("propulsion", "gross_tonnage", *COMMON_TYPES),
    "other": COMMON_TYPES,
}
FACT_TYPES = tuple(dict.fromkeys(t for ts in FACT_TYPES_BY_CATEGORY.values() for t in ts))
ACTIONS = ("accept", "correct", "reject", "needs_info")
WHYTE = re.compile(r"^(\d{1,2})(-\d{1,2}){2,4}$")
LOST_WORDS = re.compile(r"\b(scrapped|destroyed|lost|dismantled|cut up|sunk|sank|wrecked|foundered|torpedoed|scuttled|demolished)\b", re.I)
STALE_DAYS = 365           # a status or location read more than a year ago should be re-checked
FRESHNESS_TYPES = ("status", "location", "owner")
SINGLE_VALUE_TYPES = ("wheel_arrangement", "builder", "build_year", "owner", "status", "location", "propulsion", "gross_tonnage")
URL = re.compile(r"^https?://[^\s]+$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_whyte(value: str) -> list[int]:
    v = (value or "").strip()
    if not WHYTE.match(v):
        raise Unprocessable(f"{value!r} is not Whyte notation (for example 4-6-2 or 4-8-8-4)")
    return [int(x) for x in v.split("-")]


def wheel_svg(value: str) -> str:
    """Side-view diagram: leading wheels, drivers (large, in groups), trailing wheels. Front is on the left."""
    groups = parse_whyte(value)
    r_small, r_big, gap, pad = 7, 14, 6, 14
    x, y0, parts = pad, 44, []
    for gi, n in enumerate(groups):
        # in a 4-8-8-4 the first and last groups are carrying wheels and the middle groups are drivers
        big = 0 < gi < len(groups) - 1 or (len(groups) == 3 and gi == 1)
        r = r_big if big else r_small
        for _ in range(n):
            x += r
            parts.append(f'<circle cx="{x}" cy="{y0 - r + 2}" r="{r}" fill="{"#333" if big else "#999"}"/>')
            x += r + gap
        x += 6
    width = x + pad
    label = html.escape(value)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="70" viewBox="0 0 {width} 70" '
            f'role="img" aria-label="Wheel arrangement {label}"><line x1="4" y1="{y0 + 2}" x2="{width - 4}" '
            f'y2="{y0 + 2}" stroke="#555" stroke-width="2"/>{"".join(parts)}'
            f'<text x="{pad}" y="12" font-family="sans-serif" font-size="11">{label} (Whyte)</text></svg>')


MAX_PENDING_PER_USER = 30      # unreviewed contributions one person may have waiting (limits flooding)
MAX_TEXT = 300
CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _clean(text, limit=MAX_TEXT) -> str:
    t = CTRL.sub(" ", text or "").strip()
    if len(t) > limit:
        raise BadRequest(f"text is longer than {limit} characters")
    return t


def _check_source(source_url, source_archive_id, as_of, source_note=None):
    if not ((source_url or "").strip() or (source_archive_id or "").strip() or (source_note or "").strip()):
        raise Unprocessable("a fact needs a source: a web address, an archive ID, or a note saying how you know it")
    if source_url and not URL.match(source_url.strip()):
        raise Unprocessable("source_url must be an http(s) address")
    if not DATE.match(as_of or ""):
        raise Unprocessable("as_of must be a date, YYYY-MM-DD (when the source was read)")


def _loco(conn, loco_id: int):
    row = conn.execute("SELECT * FROM locomotives WHERE loco_id=?", (loco_id,)).fetchone()
    if not row:
        raise NotFound(f"no locomotive {loco_id}")
    return row


def add_locomotive(conn, actor: Actor, name: str, railroad: str, class_name: str, number: str,
                   category: str = "locomotive") -> dict:
    """Add a subject. For a locomotive: railroad and number. For an ocean liner: the line (operator) and an identifier
    such as the yard number. The column names are historical; the meaning depends on the category."""
    require(actor, "loco_add")
    if category not in CATEGORIES:
        raise BadRequest(f"category must be one of {', '.join(CATEGORIES)}")
    vals = [_clean(v, 120) for v in (name, railroad, class_name, number)]
    if not all(vals):
        raise BadRequest("name, operator (railroad or line), class and identifier (number) are all required")
    if conn.execute("SELECT 1 FROM locomotives WHERE railroad=? AND number=?", (vals[1], vals[3])).fetchone():
        raise Conflict("this railroad and number are already recorded")
    cur = conn.execute("INSERT INTO locomotives (name,railroad,class_name,number,category,created_by,created_at) VALUES (?,?,?,?,?,?,?)",
                       (*vals, category, actor.name, audit.now()))
    audit.log(conn, actor.name, actor.role, "loco_add", "locomotive", cur.lastrowid,
              {"category": category, "railroad": vals[1], "number": vals[3]})
    conn.commit()
    return {"loco_id": cur.lastrowid, "name": vals[0]}


def add_fact(conn, actor: Actor, loco_id: int, fact_type: str, value: str, source_url: str | None = None,
             source_archive_id: str | None = None, as_of: str = "", sensitive: bool = False,
             source_note: str | None = None) -> dict:
    """Anyone may contribute. The fact is stored as a CANDIDATE; nothing is shown or quoted until a Curator verifies it."""
    require(actor, "loco_add")
    sub = _loco(conn, loco_id)
    pending = conn.execute("SELECT COUNT(*) FROM loco_facts WHERE entered_by=? AND status='candidate'",
                           (actor.name,)).fetchone()[0]
    if pending >= MAX_PENDING_PER_USER and actor.role not in ("Curator", "Admin"):
        raise Conflict(f"you already have {pending} contributions waiting for review; please wait for a curator")
    source_note = _clean(source_note)
    as_of = (as_of or "").strip() or audit.now()[:10]
    allowed = FACT_TYPES_BY_CATEGORY[sub["category"]]
    if fact_type not in allowed:
        raise BadRequest(f"for a {sub['category'].replace('_', ' ')}, fact_type must be one of {', '.join(allowed)}")
    value = _clean(value)
    if not value:
        raise BadRequest("value is required")
    _check_source(source_url, source_archive_id, as_of, source_note)
    if source_archive_id and not conn.execute("SELECT 1 FROM items WHERE archive_id=?", (source_archive_id,)).fetchone():
        raise Unprocessable(f"archive item {source_archive_id} does not exist")
    if fact_type == "wheel_arrangement":
        parse_whyte(value)
    if fact_type == "build_year" and not re.match(r"^\d{4}(-\d{4})?$", value):
        raise Unprocessable("build_year must be a year such as 1941 or a range such as 1942-1946")
    cur = conn.execute(
        "INSERT INTO loco_facts (loco_id,fact_type,value,source_url,source_archive_id,source_note,as_of,status,sensitive,entered_by,entered_at)"
        " VALUES (?,?,?,?,?,?,?, 'candidate',?,?,?)",
        (loco_id, fact_type, value, (source_url or "").strip() or None, (source_archive_id or "").strip() or None,
         source_note or None, as_of, 1 if sensitive else 0, actor.name, audit.now()))
    audit.log(conn, actor.name, actor.role, "loco_fact_add", "loco_fact", cur.lastrowid,
              {"loco_id": loco_id, "type": fact_type, "sensitive": bool(sensitive)})
    conn.commit()
    return {"fact_id": cur.lastrowid, "status": "candidate"}


def review_fact(conn, actor: Actor, fact_id: int, action: str, new_value: str | None = None,
                reason: str | None = None, as_of: str | None = None) -> dict:
    require(actor, "loco_review")
    if action not in ACTIONS:
        raise BadRequest(f"action must be one of {', '.join(ACTIONS)}")
    f = conn.execute("SELECT * FROM loco_facts WHERE fact_id=?", (fact_id,)).fetchone()
    if not f:
        raise NotFound(f"no fact {fact_id}")
    if f["superseded_by"] is not None:
        raise Conflict("this fact was already superseded by a correction")
    if action != "accept" and not (reason or "").strip():
        raise BadRequest("a reason is required to correct, reject or mark needs-info")
    ts, result = audit.now(), fact_id
    if action == "accept":
        if f["status"] == "rejected":
            raise Conflict("a rejected fact cannot be accepted; correct it instead")
        conn.execute("UPDATE loco_facts SET status='verified', reviewed_by=?, reviewed_at=?, reason=? WHERE fact_id=?",
                     (actor.name, ts, reason, fact_id))
    elif action == "reject":
        conn.execute("UPDATE loco_facts SET status='rejected', reviewed_by=?, reviewed_at=?, reason=? WHERE fact_id=?",
                     (actor.name, ts, reason, fact_id))
    elif action == "needs_info":
        conn.execute("UPDATE loco_facts SET status='needs-info', reviewed_by=?, reviewed_at=?, reason=? WHERE fact_id=?",
                     (actor.name, ts, reason, fact_id))
    else:
        if not (new_value or "").strip():
            raise BadRequest("new_value is required to correct a fact")
        if f["fact_type"] == "wheel_arrangement":
            parse_whyte(new_value)
        new_asof = as_of or f["as_of"]
        _check_source(f["source_url"], f["source_archive_id"], new_asof, f["source_note"])
        cur = conn.execute(
            "INSERT INTO loco_facts (loco_id,fact_type,value,source_url,source_archive_id,source_note,as_of,status,sensitive,entered_by,entered_at,reviewed_by,reviewed_at,reason)"
            " VALUES (?,?,?,?,?,?,?, 'corrected',?,?,?,?,?,?)",
            (f["loco_id"], f["fact_type"], _clean(new_value), f["source_url"], f["source_archive_id"], f["source_note"], new_asof,
             f["sensitive"], actor.name, ts, actor.name, ts, reason))
        conn.execute("UPDATE loco_facts SET status='rejected', superseded_by=?, reviewed_by=?, reviewed_at=?, reason=? WHERE fact_id=?",
                     (cur.lastrowid, actor.name, ts, reason, fact_id))
        result = cur.lastrowid
    audit.log(conn, actor.name, actor.role, "loco_fact_review", "loco_fact", fact_id,
              {"action": action, "old": f["value"], "new": new_value if action == "correct" else None, "reason": reason})
    conn.commit()
    return {"fact_id": result, "action": action}


def _visible(actor: Actor) -> bool:
    try:
        require(actor, "loco_view_sensitive")
        return True
    except Exception:
        return False


def _facts(conn, loco_id: int, actor: Actor, include_candidates: bool) -> list[dict]:
    st = "('verified','corrected')" if not include_candidates else "('verified','corrected','candidate','needs-info')"
    rows = conn.execute(f"SELECT * FROM loco_facts WHERE loco_id=? AND superseded_by IS NULL AND status IN {st} "
                        "ORDER BY fact_id", (loco_id,)).fetchall()
    can = _visible(actor)
    return [dict(r) for r in rows if can or not r["sensitive"]]


def _days_between(a: str, b: str) -> int:
    from datetime import date
    try:
        return (date.fromisoformat(b) - date.fromisoformat(a)).days
    except ValueError:
        return 0


def find_conflicts(facts: list[dict]) -> list[dict]:
    """Disagreement tracking: two live facts of one single-valued type with different values. Both are kept and shown;
    a curator decides (reject one, or correct). Nothing is silently chosen."""
    out = []
    for t in SINGLE_VALUE_TYPES:
        same = [f for f in facts if f["fact_type"] == t]
        if len({f["value"].strip().lower() for f in same}) > 1:
            out.append({"fact_type": t, "values": [{"fact_id": f["fact_id"], "value": f["value"], "source_url": f["source_url"],
                                                    "source_note": f["source_note"], "as_of": f["as_of"]} for f in same]})
    return out


def get_locomotive(conn, actor: Actor, loco_id: int, include_candidates: bool = False) -> dict:
    require(actor, "loco_view")
    if include_candidates:
        require(actor, "search_candidates")
    l = dict(_loco(conn, loco_id))
    facts = _facts(conn, loco_id, actor, include_candidates)
    by = {}
    for f in facts:
        by.setdefault(f["fact_type"], f)
    wa = by.get("wheel_arrangement") if l["category"] == "locomotive" else None
    today = audit.now()[:10]
    for f in facts:
        f["stale"] = f["fact_type"] in FRESHNESS_TYPES and _days_between(f["as_of"], today) > STALE_DAYS
    l["facts"] = facts
    l["conflicts"] = find_conflicts(facts)
    l["wheel_arrangement"] = wa["value"] if wa else None
    l["wheel_svg"] = wheel_svg(wa["value"]) if wa else None
    st = by.get("status")
    l["lost"] = bool(st and LOST_WORDS.search(st["value"]))
    l["related_drawings"] = related_drawings(conn, l["class_name"]) if l["category"] == "locomotive" else []
    return l


def search_locomotives(conn, actor: Actor, q: str | None = None, wheel: str | None = None, lost: bool | None = None,
                       include_candidates: bool = False, category: str | None = None) -> list[dict]:
    require(actor, "loco_view")
    if category and category not in CATEGORIES:
        raise BadRequest(f"category must be one of {', '.join(CATEGORIES)}")
    out = []
    for r in conn.execute("SELECT loco_id FROM locomotives " + ("WHERE category=? " if category else "") + "ORDER BY category, railroad, number",
                          (category,) if category else ()):
        l = get_locomotive(conn, actor, r["loco_id"], include_candidates)
        if not l["facts"]:
            continue                       # nothing verified yet: not shown in the default view
        text = " ".join([l["name"], l["railroad"], l["class_name"], l["number"], *[f["value"] for f in l["facts"]]]).lower()
        if q and not all(w in text for w in q.lower().split()):
            continue
        if wheel and l["category"] != "locomotive":
            continue
        if wheel and wheel.strip() not in [f["value"] for f in l["facts"] if f["fact_type"] == "wheel_arrangement"]:
            continue
        if lost is not None and l["lost"] != lost:
            continue
        out.append({k: l[k] for k in ("loco_id", "name", "category", "railroad", "class_name", "number", "wheel_arrangement", "lost")}
                   | {"facts": len(l["facts"]), "conflicts": len(l["conflicts"]),
                                                   "stale": sum(1 for f in l["facts"] if f["stale"])})
    if q:   # a match in the name comes before a match only in some fact's text
        out.sort(key=lambda r: q.lower() not in r["name"].lower())
    return out


def contribution_queue(conn, actor: Actor) -> list[dict]:
    """Unreviewed contributions, oldest first, for curators."""
    require(actor, "loco_queue")
    rows = conn.execute(
        "SELECT f.*, l.name, l.railroad, l.number, l.class_name FROM loco_facts f JOIN locomotives l USING (loco_id) "
        "WHERE f.status IN ('candidate','needs-info') AND f.superseded_by IS NULL ORDER BY f.fact_id").fetchall()
    return [dict(r) for r in rows]


def related_drawings(conn, class_name: str) -> list[dict]:
    """Verified drawings in the catalogue whose locomotive class matches (exact, case-insensitive)."""
    from .catalogue import SEARCHABLE_STATES
    states = ",".join(f"'{s}'" for s in SEARCHABLE_STATES)
    rows = conn.execute(
        f"SELECT i.archive_id, d.value AS drawing_no FROM items i "
        f"JOIN fields c ON c.archive_id=i.archive_id AND c.name='locomotive_class' AND c.superseded_by IS NULL "
        f"AND c.status IN ('verified','corrected') AND UPPER(c.value)=UPPER(?) "
        f"LEFT JOIN fields d ON d.archive_id=i.archive_id AND d.name='drawing_no' AND d.superseded_by IS NULL "
        f"AND d.status IN ('verified','corrected') WHERE i.locked=0 AND i.state IN ({states})", (class_name,)).fetchall()
    return [dict(r) for r in rows]


def load_seed(conn, actor: Actor, path: Path) -> dict:
    """Load source-cited seed facts as candidates (never verified)."""
    data = json.loads(Path(path).read_text())
    made = facts = 0
    for l in data["locomotives"]:
        row = conn.execute("SELECT loco_id FROM locomotives WHERE railroad=? AND number=?",
                           (l["railroad"], l["number"])).fetchone()
        if row:
            lid = row["loco_id"]
        else:
            lid = add_locomotive(conn, actor, l["name"], l["railroad"], l["class_name"], l["number"],
                                 l.get("category", "locomotive"))["loco_id"]
            made += 1
        have = {(r["fact_type"], r["value"]) for r in conn.execute("SELECT fact_type,value FROM loco_facts WHERE loco_id=?", (lid,))}
        for f in l["facts"]:
            if (f["fact_type"], f["value"]) in have:
                continue
            add_fact(conn, actor, lid, f["fact_type"], f["value"], f.get("source_url"), None, f["as_of"],
                     bool(f.get("sensitive")))
            facts += 1
    return {"locomotives": made, "facts": facts}
