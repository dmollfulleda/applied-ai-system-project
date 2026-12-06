"""K5 Engineering authority boundary (FR-10, NFR-04).

`decide()` below is the ONLY code in the system that writes
fields.engineering_status to anything other than its default or
'pending_engineer'. tests/test_authority.py enforces that with a source scan,
plus a 403 test for every non-Engineer role.
"""
from __future__ import annotations

from . import audit
from .auth import Actor, require
from .errors import BadRequest, Conflict, Forbidden, NotFound

ENGINEER_STATUSES = ("approved_for_use", "not_approved")


def escalate(conn, actor: Actor, field_id: int, question: str) -> dict:
    require(actor, "escalate")
    if not (question or "").strip():
        raise BadRequest("question is required")
    if not conn.execute("SELECT 1 FROM fields WHERE field_id=?", (field_id,)).fetchone():
        raise NotFound(f"no field {field_id}")
    cur = conn.execute(
        "INSERT INTO escalations (field_id, question, raised_by, ts) VALUES (?,?,?,?)",
        (field_id, question.strip(), actor.name, audit.now()))
    conn.execute("UPDATE fields SET engineering_status='pending_engineer' WHERE field_id=?", (field_id,))
    audit.log(conn, actor.name, actor.role, "escalated", "field", field_id, {"question": question})
    conn.commit()
    return {"escalation_id": cur.lastrowid, "field_id": field_id, "engineering_status": "pending_engineer"}


def decide(conn, actor: Actor, escalation_id: int, decision: str, engineering_status: str) -> dict:
    require(actor, "engineer_decide")
    if actor.role != "Engineer":                      # defence in depth
        raise Forbidden("only the engineer of record may set engineering status")
    if engineering_status not in ENGINEER_STATUSES:
        raise BadRequest(f"engineering_status must be one of {', '.join(ENGINEER_STATUSES)}")
    if not (decision or "").strip():
        raise BadRequest("a reasoned decision is required")
    esc = conn.execute("SELECT * FROM escalations WHERE escalation_id=?", (escalation_id,)).fetchone()
    if not esc:
        raise NotFound(f"no escalation {escalation_id}")
    if esc["decided_ts"]:
        raise Conflict("escalation already decided")
    conn.execute("UPDATE escalations SET engineer=?, decision=?, engineering_status=?, decided_ts=? WHERE escalation_id=?",
                 (actor.name, decision.strip(), engineering_status, audit.now(), escalation_id))
    conn.execute("UPDATE fields SET engineering_status=? WHERE field_id=?", (engineering_status, esc["field_id"]))
    audit.log(conn, actor.name, actor.role, "engineering_decision", "field", esc["field_id"],
              {"escalation_id": escalation_id, "status": engineering_status, "decision": decision})
    conn.commit()
    return {"escalation_id": escalation_id, "field_id": esc["field_id"], "engineering_status": engineering_status}


def list_escalations(conn, pending_only: bool = False) -> list[dict]:
    q = "SELECT * FROM escalations" + (" WHERE decided_ts IS NULL" if pending_only else "") + " ORDER BY escalation_id"
    return [dict(r) for r in conn.execute(q)]
