"""C8 Search & Retrieval (control K4; FR-11, NFR-03, NFR-10).

Default: verified records only. Candidates appear only when explicitly asked
for, only for roles allowed to see them, and every candidate-derived value is
labelled. Search never reads a value from a rejected or superseded field.
"""
from __future__ import annotations

from . import rules
from .auth import Actor, require
from .catalogue import SEARCHABLE_STATES, field_dict
from .config import VIEWER_DOWNLOAD_BLOCKED, Config
from .errors import Forbidden

HEADLINE = ("drawing_no", "title", "revision", "locomotive_class", "assembly", "drawing_type", "date")


def _active(conn, archive_ids: list[str], accepted_only: bool):
    if not archive_ids:
        return {}
    ph = ",".join("?" * len(archive_ids))
    statuses = "('verified','corrected')" if accepted_only else "('verified','corrected','candidate','needs-info')"
    rows = conn.execute(
        f"SELECT * FROM fields WHERE archive_id IN ({ph}) AND superseded_by IS NULL AND status IN {statuses} "
        "ORDER BY field_id", archive_ids).fetchall()
    out: dict[str, list] = {}
    for r in rows:
        out.setdefault(r["archive_id"], []).append(r)
    return out


def search(cfg: Config, conn, actor: Actor, locomotive_class: str | None = None, assembly: str | None = None,
           component: str | None = None, drawing_no: str | None = None, q: str | None = None,
           include_candidates: bool = False, limit: int = 100) -> list[dict]:
    require(actor, "search")
    if include_candidates:
        require(actor, "search_candidates")
    joins, where, args = [], ["i.locked = 0"], []

    def has(name: str, cond: str, vals: list, idx: int):
        joins.append(f"JOIN fields f{idx} ON f{idx}.archive_id = i.archive_id AND f{idx}.name = '{name}' "
                     f"AND f{idx}.superseded_by IS NULL AND f{idx}.status IN {{st}}")
        where.append(cond.format(a=f"f{idx}"))
        args.extend(vals)

    if include_candidates:
        states = "(" + ",".join(f"'{s}'" for s in (*SEARCHABLE_STATES, "IN_REVIEW", "NEEDS_INFO")) + ")"
        fstat = "('verified','corrected','candidate','needs-info')"
    else:
        states = "(" + ",".join(f"'{s}'" for s in SEARCHABLE_STATES) + ")"
        fstat = "('verified','corrected')"
    where.append(f"i.state IN {states}")

    n = 0
    if locomotive_class:
        n += 1
        has("locomotive_class", "UPPER({a}.value) = UPPER(?)", [locomotive_class.strip()], n)
    if assembly:
        n += 1
        has("assembly", "{a}.value = ?", [assembly.strip().lower().replace(" ", "_")], n)
    if drawing_no:
        p = rules.parse_drawing_no(cfg, drawing_no)
        n += 1
        if p:   # matches the sheet and every revision of it
            has("drawing_no", "({a}.value = ? OR {a}.value LIKE ? || '-%')", [p["base"], p["base"]], n)
        else:
            has("drawing_no", "{a}.value LIKE '%' || ? || '%'", [rules.normalize_drawing_no(drawing_no)], n)
    if component:
        n += 1
        joins.append(f"JOIN fields f{n} ON f{n}.archive_id = i.archive_id AND f{n}.superseded_by IS NULL "
                     f"AND f{n}.name IN ('part_row','title') AND f{n}.status IN {{st}}")
        where.append(f"LOWER(f{n}.value) LIKE '%' || LOWER(?) || '%'")
        args.append(component.strip())
    if q:
        n += 1
        joins.append(f"JOIN fields f{n} ON f{n}.archive_id = i.archive_id AND f{n}.superseded_by IS NULL "
                     f"AND f{n}.name IN ('title','drawing_no','part_row','railroad_works') AND f{n}.status IN {{st}}")
        where.append(f"LOWER(f{n}.value) LIKE '%' || LOWER(?) || '%'")
        args.append(q.strip())

    sql = ("SELECT DISTINCT i.archive_id FROM items i " + " ".join(joins).replace("{st}", fstat)
           + " WHERE " + " AND ".join(where) + " ORDER BY i.archive_id LIMIT ?")
    ids = [r["archive_id"] for r in conn.execute(sql, [*args, limit]).fetchall()]
    fields = _active(conn, ids, accepted_only=not include_candidates)
    items = {r["archive_id"]: r for r in conn.execute(
        f"SELECT archive_id, state, rights_class, source_holder, collection FROM items "
        f"WHERE archive_id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
    results = []
    for aid in ids:
        flds = fields.get(aid, [])
        rec = {"archive_id": aid, "state": items[aid]["state"], "source_holder": items[aid]["source_holder"],
               "collection": items[aid]["collection"], "citations": []}
        for r in flds:
            fd = field_dict(r)
            accepted = r["status"] in rules.ACCEPTED
            if r["name"] in HEADLINE and r["name"] not in rec:
                rec[r["name"]] = r["value"]
                if not accepted:
                    rec.setdefault("candidate_fields", []).append(r["name"])
            rec["citations"].append({"field": r["name"], "value": r["value"], "region": fd["region"],
                                     "status": r["status"],
                                     "label": fd.get("label") or (None if accepted else "CANDIDATE — not reviewed"),
                                     "engineering_status": r["engineering_status"]})
        rec["download_allowed"] = not (actor.role == "Viewer" and items[aid]["rights_class"] in VIEWER_DOWNLOAD_BLOCKED)
        rec["contains_candidates"] = any(c["status"] in ("candidate", "needs-info") for c in rec["citations"])
        results.append(rec)
    return results


def can_view_image(actor: Actor, rights_class: str) -> None:
    """NFR-07: Viewer cannot download in-copyright or restricted items."""
    require(actor, "view_image")
    if actor.role == "Viewer" and rights_class in VIEWER_DOWNLOAD_BLOCKED:
        raise Forbidden("rights do not allow this role to download the image")
