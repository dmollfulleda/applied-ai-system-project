"""FR-09, NFR-02, NFR-03: review workbench behaviour and item state."""
import pytest

from helpers import raw_from_record, record, region, sheet_png


def _extracted(api, extractor, i=0, **raw_kw):
    aid = api.register(sheet_png("base", i), f"s{i}.png")
    extractor.by_id[aid] = raw_from_record(record(i), **raw_kw)
    assert api.extract(aid).status_code == 200
    return aid


def _field(api, aid, name):
    return next(f for f in api.item(aid)["fields"] if f["name"] == name and f["superseded_by"] is None)


def _review(api, fid, role="Curator", **body):
    return api.req("post", f"/fields/{fid}/review", role=role, json=body)


def test_queue_lists_title_block_fields_lowest_confidence_first(api, extractor):
    aid = _extracted(api, extractor)
    q = api.req("get", "/review/queue").get_json()
    assert {f["name"] for f in q} >= {"drawing_no", "title", "locomotive_class", "assembly"}
    confs = [f["confidence"] or 0 for f in q]
    assert confs == sorted(confs)
    assert all(f["crop_url"].startswith("/fields/") for f in q)


def test_crop_image_is_served_for_a_field(api, extractor):
    aid = _extracted(api, extractor)
    fid = _field(api, aid, "title")["field_id"]
    r = api.req("get", f"/fields/{fid}/crop")
    assert r.status_code == 200 and r.mimetype == "image/png" and r.data[:4] == b"\x89PNG"


def test_item_is_verified_only_when_every_title_block_field_is_decided(api, extractor):
    aid = _extracted(api, extractor)
    names = [f["name"] for f in api.item(aid)["fields"]]
    for n in names[:-1]:
        r = _review(api, _field(api, aid, n)["field_id"], action="accept")
        assert r.get_json()["item_state"] == "IN_REVIEW"
    r = _review(api, _field(api, aid, names[-1])["field_id"], action="accept")
    assert r.get_json()["item_state"] == "VERIFIED"


def test_every_decision_records_actor_time_and_reason(api, extractor, db):
    aid = _extracted(api, extractor)
    fid = _field(api, aid, "scale")["field_id"]
    _review(api, fid, action="reject", reason="smudged")
    row = db.execute("SELECT * FROM review_actions WHERE field_id=?", (fid,)).fetchone()
    assert (row["actor"], row["action"], row["reason"]) == ("cora", "reject", "smudged") and row["ts"]
    ev = db.execute("SELECT * FROM audit WHERE event='field_review' AND entity_id=?", (str(fid),)).fetchone()
    assert ev["actor"] == "cora" and ev["role"] == "Curator"


def test_correction_creates_a_new_value_and_never_overwrites(api, extractor, db):
    aid = _extracted(api, extractor, override={"title": "BOILER SHEL COURSES DETAIL"})
    old = _field(api, aid, "title")
    r = _review(api, old["field_id"], action="correct", new_value="BOILER SHELL COURSES DETAIL", reason="typo in model output")
    assert r.status_code == 200
    new = r.get_json()["field"]
    assert new["status"] == "corrected" and new["origin"] == "curator" and new["region"] == old["region"]
    row = db.execute("SELECT * FROM fields WHERE field_id=?", (old["field_id"],)).fetchone()
    assert row["value"] == "BOILER SHEL COURSES DETAIL" and row["superseded_by"] == new["field_id"]   # history kept
    rv = db.execute("SELECT old_value, new_value FROM review_actions WHERE field_id=?", (old["field_id"],)).fetchone()
    assert (rv["old_value"], rv["new_value"]) == ("BOILER SHEL COURSES DETAIL", "BOILER SHELL COURSES DETAIL")


def test_field_without_region_cannot_be_verified(api, extractor):
    aid = _extracted(api, extractor, extra_fields=[{"name": "title", "value": "X", "region": None, "confidence": 0.9}])
    bad = next(f for f in api.item(aid)["fields"] if f["value"] == "X")
    r = _review(api, bad["field_id"], action="accept")
    assert r.status_code == 422                                                  # NFR-02


def test_reason_is_required_to_reject_and_correct(api, extractor):
    aid = _extracted(api, extractor)
    fid = _field(api, aid, "scale")["field_id"]
    assert _review(api, fid, action="reject").status_code == 400
    assert _review(api, fid, action="correct", new_value="1:4").status_code == 400
    assert _review(api, fid, action="bogus").status_code == 400


def test_needs_info_moves_item_to_needs_info_and_back(api, extractor):
    aid = _extracted(api, extractor)
    fid = _field(api, aid, "scale")["field_id"]
    r = _review(api, fid, action="needs_info", reason="cannot read scale")
    assert r.get_json()["item_state"] == "NEEDS_INFO"
    r = _review(api, fid, action="reject", reason="scale not shown on sheet")
    assert r.get_json()["item_state"] == "IN_REVIEW"


def test_correcting_drawing_number_must_match_profile(api, extractor):
    aid = _extracted(api, extractor)
    fid = _field(api, aid, "drawing_no")["field_id"]
    assert _review(api, fid, action="correct", new_value="NOT A NUMBER", reason="x").status_code == 422


def test_only_curators_can_review(api, extractor):
    aid = _extracted(api, extractor)
    fid = _field(api, aid, "title")["field_id"]
    for role in ("Volunteer", "Engineer", "Viewer", "Admin"):
        assert _review(api, fid, role=role, action="accept").status_code == 403, role


def test_missing_identity_is_refused(client):
    assert client.get("/search").status_code == 403
    assert client.get("/search", headers={"X-User": "x", "X-Role": "Wizard"}).status_code == 403
