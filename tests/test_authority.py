"""FR-10, NFR-04: engineering authority stays outside the pipeline. Highest-priority tests."""
import re
from pathlib import Path

import pytest

from helpers import raw_from_record, record, sheet_png

ROOT = Path(__file__).resolve().parents[1]


def _verified_item(api, extractor):
    aid = api.register(sheet_png("base", 0), "s.png")
    extractor.by_id[aid] = raw_from_record(record(0))
    api.extract(aid)
    item = api.accept_all(aid)
    assert item["state"] == "VERIFIED"
    return aid, next(f for f in item["fields"] if f["name"] == "drawing_no")["field_id"]


def _escalate(api, fid):
    r = api.req("post", "/escalations", role="Curator", json={"field_id": fid, "question": "Is this bore diameter fit for a new piston ring?"})
    assert r.status_code == 201
    return r.get_json()["escalation_id"]


def test_only_the_engineer_can_decide_every_other_role_gets_403(api, extractor):
    aid, fid = _verified_item(api, extractor)
    eid = _escalate(api, fid)
    body = {"decision": "approved after checking against the boiler inspection record", "engineering_status": "approved_for_use"}
    for role in ("Volunteer", "Curator", "Viewer", "Admin"):
        r = api.req("post", f"/escalations/{eid}/decision", role=role, json=body)
        assert r.status_code == 403, role
    assert api.item(aid)["fields"][0]["engineering_status"] == "pending_engineer"
    ok = api.req("post", f"/escalations/{eid}/decision", role="Engineer", json=body)
    assert ok.status_code == 200 and ok.get_json()["engineering_status"] == "approved_for_use"


def test_engineer_decision_is_logged_with_name_and_reason(api, extractor, db):
    _, fid = _verified_item(api, extractor)
    eid = _escalate(api, fid)
    api.req("post", f"/escalations/{eid}/decision", role="Engineer",
            json={"decision": "not legible enough, re-measure the part", "engineering_status": "not_approved"})
    ev = db.execute("SELECT * FROM audit WHERE event='engineering_decision'").fetchone()
    assert ev["actor"] == "enzo" and "re-measure" in ev["detail"]


def test_review_and_verification_never_change_engineering_status(api, extractor):
    aid, _ = _verified_item(api, extractor)
    assert {f["engineering_status"] for f in api.item(aid)["fields"]} == {"not_assessed"}   # verified != approved


def test_escalation_marks_the_field_pending_engineer(api, extractor):
    aid, fid = _verified_item(api, extractor)
    _escalate(api, fid)
    assert next(f for f in api.item(aid)["fields"] if f["field_id"] == fid)["engineering_status"] == "pending_engineer"


def test_decision_values_are_restricted_and_cannot_be_decided_twice(api, extractor):
    _, fid = _verified_item(api, extractor)
    eid = _escalate(api, fid)
    assert api.req("post", f"/escalations/{eid}/decision", role="Engineer",
                   json={"decision": "ok", "engineering_status": "verified"}).status_code == 400
    good = {"decision": "ok", "engineering_status": "approved_for_use"}
    assert api.req("post", f"/escalations/{eid}/decision", role="Engineer", json=good).status_code == 200
    assert api.req("post", f"/escalations/{eid}/decision", role="Engineer", json=good).status_code == 409


def test_no_other_code_path_writes_engineering_status():
    """Static check: only escalation.py may set a field's engineering_status."""
    pat = re.compile(r"UPDATE\s+fields\s+SET[^;\"']*engineering_status", re.I)
    offenders = [p.name for p in (ROOT / "roundhouse").glob("*.py") if p.name != "escalation.py" and pat.search(p.read_text())]
    assert offenders == []
    esc = (ROOT / "roundhouse" / "escalation.py").read_text()
    writes = pat.findall(esc)
    assert len(writes) == 2          # 'pending_engineer' on escalate, the engineer's status in decide()
    assert "approved_for_use" not in "".join(p.read_text() for p in (ROOT / "roundhouse").glob("*.py") if p.name not in ("escalation.py", "auth.py"))


def test_extraction_output_cannot_smuggle_an_engineering_status(api, extractor, db):
    aid = api.register(sheet_png("base", 0), "s.png")
    raw = raw_from_record(record(0))
    raw["fields"][0]["engineering_status"] = "approved_for_use"        # a model trying to approve itself
    extractor.by_id[aid] = raw
    api.extract(aid)
    assert db.execute("SELECT DISTINCT engineering_status FROM fields").fetchall()[0][0] == "not_assessed"
