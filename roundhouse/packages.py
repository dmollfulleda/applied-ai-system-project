"""C9 Package Service (control K4; FR-12, NFR-02).

Builds a drawing-set package from VERIFIED records only: the latest revision of
each sheet for one class and assembly, the known gaps, and a short finding aid.
The finding-aid prose may come from a GenAI writer, so a deterministic citation
check (also run again at release) refuses any package where a line is not backed
by a verified record + region, or where the prose mentions an archive ID or
drawing number that is not in the package.
"""
from __future__ import annotations

import json
import re
from typing import Protocol

from . import audit, rules
from .auth import Actor, require
from .catalogue import SEARCHABLE_STATES, set_state
from .config import Config
from .errors import Conflict, NotFound, Unprocessable


class FindingAidWriter(Protocol):
    def compose(self, locomotive_class: str, assembly: str, lines: list[dict], gaps: list[dict]) -> str: ...


class TemplateWriter:
    """Deterministic default; no model involved."""

    def compose(self, locomotive_class, assembly, lines, gaps) -> str:
        parts = [f"Drawing set for class {locomotive_class}, assembly {assembly.replace('_', ' ')}: "
                 f"{len(lines)} verified sheet(s) at their latest revision."]
        for l in lines:
            rev = f" rev {l['revision']}" if l.get("revision") else ""
            parts.append(f"{l['drawing_no']}{rev} - {l.get('title') or 'untitled'} [{l['archive_id']}].")
        if gaps:
            parts.append("Known gaps: " + "; ".join(f"{g['drawing_no']} ({g['kind'].replace('_', ' ')})" for g in gaps) + ".")
        else:
            parts.append("No referenced drawings are missing from the verified catalogue.")
        parts.append("Transcribed dimensions and parts lists are not engineering-verified; "
                     "fitness for fabrication is decided by the engineer of record.")
        return " ".join(parts)


class LLMFindingAidWriter:
    """Optional: ask a text model to write the prose from VERIFIED records only (no images).
    Its output still has to pass citation_check before a curator can release the package."""

    def __init__(self, extractor_like):
        self.llm = extractor_like  # any object with .complete(prompt) -> str

    def compose(self, locomotive_class, assembly, lines, gaps) -> str:
        prompt = ("Write a short finding aid (max 120 words) for this drawing set. Use ONLY the facts in the JSON. "
                  "Do not mention any drawing number or archive ID that is not in the JSON.\n"
                  + json.dumps({"class": locomotive_class, "assembly": assembly, "lines": lines, "gaps": gaps}))
        return self.llm.complete(prompt)


def _accepted_field(conn, archive_id, name):
    return conn.execute(
        "SELECT * FROM fields WHERE archive_id=? AND name=? AND superseded_by IS NULL AND status IN ('verified','corrected') "
        "ORDER BY field_id DESC LIMIT 1", (archive_id, name)).fetchone()


def citation_check(cfg: Config, conn, lines: list[dict], finding_aid: str, gaps: list[dict]) -> list[str]:
    problems: list[str] = []
    seen_bases: set[str] = set()
    for l in lines:
        aid = l.get("archive_id")
        item = conn.execute("SELECT state, locked FROM items WHERE archive_id=?", (aid,)).fetchone() if aid else None
        if not item:
            problems.append(f"line cites unknown item {aid!r}")
            continue
        if item["locked"] or item["state"] not in SEARCHABLE_STATES:
            problems.append(f"{aid} is not a verified, unlocked record")
        if not rules.valid_region(l.get("region")):
            problems.append(f"{aid} line has no valid source region")
        f = _accepted_field(conn, aid, "drawing_no")
        if not f or f["x"] is None:
            problems.append(f"{aid} has no verified drawing_no with a region")
        elif l.get("region") and (round(f["x"], 4), round(f["y"], 4)) != (round(l["region"]["x"], 4), round(l["region"]["y"], 4)):
            problems.append(f"{aid} line region does not match its verified drawing_no region")
        p = rules.parse_drawing_no(cfg, l.get("drawing_no") or "")
        if p:
            if p["base"] in seen_bases:
                problems.append(f"{p['base']} appears twice (superseded sheet included?)")
            seen_bases.add(p["base"])
    allowed_ids = {l.get("archive_id") for l in lines}
    allowed_numbers = set()
    for l in lines:
        p = rules.parse_drawing_no(cfg, l.get("drawing_no") or "")
        if p:
            allowed_numbers |= {p["full"], p["base"]}
    for g in gaps:
        p = rules.parse_drawing_no(cfg, g["drawing_no"])
        allowed_numbers |= {g["drawing_no"], p["base"] if p else g["drawing_no"]}
    for tok in set(re.findall(r"RA-\d{6}", finding_aid)):
        if tok not in allowed_ids:
            problems.append(f"finding aid mentions {tok}, which is not in the package")
    for tok in set(re.findall(r"\b[A-Z]{1,3}-\d{3,6}(?:-[A-Z])?\b", finding_aid)):
        if tok.startswith("RA-"):
            continue
        if tok not in allowed_numbers and rules.parse_drawing_no(cfg, tok)["base"] not in allowed_numbers:
            problems.append(f"finding aid mentions drawing {tok}, which is not in the package")
    return problems


def create_package(cfg: Config, conn, actor: Actor, locomotive_class: str, assembly: str,
                   writer: FindingAidWriter | None = None) -> dict:
    require(actor, "package_create")
    writer = writer or TemplateWriter()
    cls = locomotive_class.strip().upper()
    asm = assembly.strip().lower().replace(" ", "_")
    states = ",".join(f"'{s}'" for s in SEARCHABLE_STATES)
    cands = conn.execute(
        f"SELECT i.archive_id FROM items i "
        "JOIN fields c ON c.archive_id=i.archive_id AND c.name='locomotive_class' AND c.superseded_by IS NULL AND c.status IN ('verified','corrected') "
        "JOIN fields a ON a.archive_id=i.archive_id AND a.name='assembly' AND a.superseded_by IS NULL AND a.status IN ('verified','corrected') "
        f"WHERE i.locked=0 AND i.state IN ({states}) AND UPPER(c.value)=? AND a.value=?", (cls, asm)).fetchall()
    ids = [r["archive_id"] for r in cands]
    superseded = {r["to_id"] for r in conn.execute(
        "SELECT to_id FROM relations WHERE type='supersedes' AND status='verified'")}
    by_base: dict[str, list[tuple[str, str]]] = {}
    excluded: list[dict] = []
    for aid in ids:
        ident = rules.item_identity(cfg, conn, aid)
        if not ident:
            continue
        if aid in superseded:
            excluded.append({"archive_id": aid, "reason": "superseded (accepted link)"})
            continue
        by_base.setdefault(ident["base"], []).append((aid, ident["rev"] or ""))
    linked = set()
    for r in conn.execute("SELECT from_id, to_id FROM relations WHERE type='duplicate_of' AND status='verified'"):
        linked |= {(r["from_id"], r["to_id"]), (r["to_id"], r["from_id"])}
    best: dict[str, dict] = {}
    conflicts: list[dict] = []
    for base, cands in by_base.items():
        top = max(rev for _, rev in cands)
        for aid, rev in cands:
            if rev != top:
                excluded.append({"archive_id": aid, "reason": "older revision"})
        tops = sorted(aid for aid, rev in cands if rev == top)
        if len(tops) == 1:
            best[base] = {"archive_id": tops[0], "rev": top or None}
        elif all((tops[0], o) in linked for o in tops[1:]):
            best[base] = {"archive_id": tops[0], "rev": top or None}      # curator confirmed they are the same sheet
            excluded += [{"archive_id": o, "reason": "duplicate (accepted link)"} for o in tops[1:]]
        else:
            # never pick between sheets that claim the same number and revision: surface it instead
            excluded += [{"archive_id": o, "reason": "same number and revision as another sheet, not linked as duplicates"} for o in tops]
            conflicts.append({"drawing_no": base, "referenced_by": None, "kind": "conflicting_sheets"})
    lines = []
    for base in sorted(best):
        aid = best[base]["archive_id"]
        dn, ti, rv = (_accepted_field(conn, aid, n) for n in ("drawing_no", "title", "revision"))
        lines.append({"archive_id": aid, "drawing_no": dn["value"], "title": ti["value"] if ti else None,
                      "revision": best[base]["rev"], "field_id": dn["field_id"],
                      "region": {"page": dn["page"], "x": dn["x"], "y": dn["y"], "w": dn["w"], "h": dn["h"]}})
    # gaps: referenced by an included sheet but not held, or held only as unverified candidates
    verified_bases = set()
    for r in conn.execute(f"SELECT i.archive_id FROM items i WHERE i.state IN ({states}) AND i.locked=0"):
        ident = rules.item_identity(cfg, conn, r["archive_id"])
        if ident:
            verified_bases.add(ident["base"])
    held_any = rules.held_bases(cfg, conn)
    gaps, seen = [], set()
    for l in lines:
        for x in conn.execute("SELECT base_no, raw FROM xrefs WHERE archive_id=? AND status != 'rejected'", (l["archive_id"],)):
            b = x["base_no"]
            if b in verified_bases or b in seen:
                continue
            seen.add(b)
            gaps.append({"drawing_no": b, "referenced_by": l["archive_id"],
                         "kind": "held_unverified" if b in held_any else "not_held"})
    gaps = conflicts + gaps
    finding = writer.compose(cls, asm, lines, gaps)
    problems = citation_check(cfg, conn, lines, finding, gaps)
    if problems:
        audit.log(conn, actor.name, actor.role, "package_citation_check_failed", "package", None, {"problems": problems})
        conn.commit()
        raise Unprocessable("package failed the citation check", problems=problems)
    cur = conn.execute(
        "INSERT INTO packages (class,assembly,state,lines,gaps,finding_aid,created_by,created_at) VALUES (?,?,?,?,?,?,?,?)",
        (cls, asm, "draft", json.dumps(lines), json.dumps(gaps), finding, actor.name, audit.now()))
    audit.log(conn, actor.name, actor.role, "package_drafted", "package", cur.lastrowid,
              {"class": cls, "assembly": asm, "lines": len(lines), "gaps": len(gaps), "excluded": excluded})
    conn.commit()
    pkg = get_package(conn, cur.lastrowid)
    pkg["excluded"] = excluded
    return pkg


def get_package(conn, package_id: int) -> dict:
    r = conn.execute("SELECT * FROM packages WHERE package_id=?", (package_id,)).fetchone()
    if not r:
        raise NotFound(f"no package {package_id}")
    d = dict(r)
    d["lines"], d["gaps"] = json.loads(r["lines"]), json.loads(r["gaps"])
    return d


def release_package(cfg: Config, conn, actor: Actor, package_id: int) -> dict:
    require(actor, "package_release")
    pkg = get_package(conn, package_id)
    if pkg["state"] == "stale":
        raise Conflict("package is stale (a listed sheet changed); generate a new package")
    if pkg["state"] == "released":
        raise Conflict("package already released")
    problems = citation_check(cfg, conn, pkg["lines"], pkg["finding_aid"], pkg["gaps"])
    if problems:
        raise Unprocessable("package failed the citation check", problems=problems)
    conn.execute("UPDATE packages SET state='released', released_by=?, released_at=? WHERE package_id=?",
                 (actor.name, audit.now(), package_id))
    for l in pkg["lines"]:
        if conn.execute("SELECT state FROM items WHERE archive_id=?", (l["archive_id"],)).fetchone()["state"] == "VERIFIED":
            set_state(conn, l["archive_id"], "RELEASED", actor.name, actor.role)
    audit.log(conn, actor.name, actor.role, "package_released", "package", package_id, {"lines": len(pkg["lines"])})
    conn.commit()
    return get_package(conn, package_id)
