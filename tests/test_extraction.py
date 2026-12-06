"""FR-03, FR-05, NFR-02, NFR-05, NFR-06, NFR-07, NFR-09: extraction, rules, retries, rights gate."""
import pytest

from helpers import ScriptedExtractor, raw_from_record, record, region, sheet_png
from roundhouse.errors import ExtractionError


def _prep(api, extractor, i=0, rights_class="public_domain", **raw_kw):
    aid = api.register(sheet_png("base", i), f"s{i}.png", rights_class=rights_class)
    extractor.by_id[aid] = raw_from_record(record(i), **raw_kw)
    return aid


def test_extraction_stores_candidates_each_with_region_and_provenance(api, extractor, db):
    aid = _prep(api, extractor)
    r = api.extract(aid)
    assert r.status_code == 200 and r.get_json()["state"] == "IN_REVIEW"
    rows = db.execute("SELECT * FROM fields WHERE archive_id=?", (aid,)).fetchall()
    assert rows and all(x["x"] is not None for x in rows)                      # 100% of fields have a region
    assert all(x["status"] == "candidate" and x["origin"] == "ai" for x in rows)
    assert all(x["model_id"] == "scripted-1" and x["prompt_version"] == "test-v1" for x in rows)


def test_model_only_ever_sees_the_derivative(api, extractor, cfg):
    aid = _prep(api, extractor)
    api.extract(aid)
    (seen,) = extractor.calls
    assert cfg.derivatives_dir in seen.parents and cfg.masters_dir not in seen.parents      # NFR-06


def test_field_without_region_is_rejected_automatically_and_logged(api, extractor, db):
    aid = _prep(api, extractor, extra_fields=[{"name": "title", "value": "INVENTED TITLE", "region": None, "confidence": 0.99}])
    api.extract(aid)
    bad = db.execute("SELECT * FROM fields WHERE archive_id=? AND value='INVENTED TITLE'", (aid,)).fetchone()
    assert bad["status"] == "rejected" and "no_region" in bad["flags"]
    assert db.execute("SELECT 1 FROM audit WHERE event='field_auto_rejected' AND entity_id=?", (str(bad["field_id"]),)).fetchone()


def test_low_confidence_illegible_and_format_flags(api, extractor, db):
    aid = _prep(api, extractor, confidence=0.5, override={"drawing_no": "ZZZ", "date": "1750-01-01"})
    api.extract(aid)
    f = {r["name"]: r for r in db.execute("SELECT * FROM fields WHERE archive_id=?", (aid,))}
    assert "low_confidence" in f["scale"]["flags"]                              # < 0.80 goes to review
    assert "drawing_no_format" in f["drawing_no"]["flags"]
    assert "date_implausible" in f["date"]["flags"]


def test_illegible_becomes_needs_info(api, extractor, db):
    aid = _prep(api, extractor, override={"scale": "illegible"})
    api.extract(aid)
    row = db.execute("SELECT status, flags FROM fields WHERE archive_id=? AND name='scale'", (aid,)).fetchone()
    assert row["status"] == "needs-info" and "illegible" in row["flags"]


def test_revision_suffix_in_drawing_number_is_detected(api, extractor, db):
    aid = _prep(api, extractor, override={"drawing_no": "d - 1187 - b"})
    api.extract(aid)
    row = db.execute("SELECT value, raw_value, flags FROM fields WHERE archive_id=? AND name='drawing_no'", (aid,)).fetchone()
    assert row["value"] == "D-1187-B" and row["raw_value"] == "d - 1187 - b"     # raw value kept for traceability
    assert "revision_letter_detected" in row["flags"]


def test_assembly_vocabulary_is_enforced(api, extractor, db):
    aid = _prep(api, extractor, override={"assembly": "Valve Gear"})
    api.extract(aid)
    assert db.execute("SELECT value FROM fields WHERE archive_id=? AND name='assembly'", (aid,)).fetchone()[0] == "valve_gear"


def test_parts_and_dimensions_are_labelled_transcribed(api, extractor):
    extra = [{"name": "part_row", "value": "1|BUSH|2", "region": region(12), "confidence": 0.9},
             {"name": "dimension", "value": "A: 12.50 IN", "region": region(13), "confidence": 0.9}]
    aid = _prep(api, extractor, extra_fields=extra)
    api.extract(aid)
    fields = {f["name"]: f for f in api.item(aid)["fields"]}
    for n in ("part_row", "dimension"):
        assert fields[n]["label"] == "transcribed — not engineering-verified"


def test_failed_attempts_retry_three_times_then_fail_without_partial_record(api, extractor, db):
    aid = api.register(sheet_png("base", 0), "s.png")
    bad = ScriptedExtractor(ExtractionError("timeout"))
    extractor.extract = bad.extract                                   # every attempt raises
    r = api.extract(aid)
    assert r.status_code == 502 and r.get_json()["state"] == "EXTRACTION_FAILED"
    assert len(bad.calls) == 3
    assert db.execute("SELECT COUNT(*) FROM fields WHERE archive_id=?", (aid,)).fetchone()[0] == 0
    assert db.execute("SELECT fail_reason FROM items WHERE archive_id=?", (aid,)).fetchone()[0] == "timeout"


def test_invalid_json_counts_as_a_failed_attempt_and_a_later_attempt_can_succeed(api, extractor, db):
    aid = api.register(sheet_png("base", 0), "s.png")
    good = raw_from_record(record(0))
    seq = ScriptedExtractor({"not": "valid"}, ExtractionError("hiccup"), good)
    extractor.extract = seq.extract
    r = api.extract(aid)
    assert r.get_json()["state"] == "IN_REVIEW" and len(seq.calls) == 3


def test_extraction_failed_item_can_be_retried(api, extractor):
    aid = api.register(sheet_png("base", 0), "s.png")
    extractor.extract = ScriptedExtractor(ExtractionError("down")).extract
    assert api.extract(aid).status_code == 502
    extractor.extract = ScriptedExtractor(raw_from_record(record(0))).extract
    assert api.extract(aid).get_json()["state"] == "IN_REVIEW"


@pytest.mark.parametrize("rights", ["in_copyright", "restricted"])
def test_rights_gate_keeps_restricted_sheets_away_from_the_model(api, extractor, db, rights):
    aid = api.register(sheet_png("base", 0), "s.png", rights_class=rights)
    extractor.by_id[aid] = raw_from_record(record(0))
    r = api.extract(aid)
    assert r.status_code == 409 and r.get_json()["error"] == "RIGHTS_BLOCKED"
    assert extractor.calls == []                                       # the model was never called
    assert api.item(aid)["state"] == "PREPARED"
    assert db.execute("SELECT 1 FROM audit WHERE event='rights_blocked'").fetchone()


def test_rights_blocked_sheet_can_be_catalogued_by_hand(api):
    aid = api.register(sheet_png("base", 0), "s.png", rights_class="restricted")
    r = api.req("post", f"/items/{aid}/fields", json={"name": "drawing_no", "value": "D-1100", "region": region(0),
                                                       "reason": "typed from the sheet"})
    assert r.status_code == 201
    fid = r.get_json()["field"]["field_id"]
    assert r.get_json()["item_state"] == "VERIFIED"                    # curator-entered value counts as approved
    assert api.item(aid)["fields"][0]["origin"] == "curator" and fid
