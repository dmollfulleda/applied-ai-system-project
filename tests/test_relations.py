"""FR-06, FR-07, FR-08: duplicates, revisions, conflicts, wanted list."""
from helpers import raw_from_record, record, sheet_png


def _load(api, extractor, kind, i, rec_over=None, raw_kw=None, name=None):
    aid = api.register(sheet_png(kind, i), name or f"{kind}{i}.png")
    rec = record(i, **(rec_over or {}))
    extractor.by_id[aid] = raw_from_record(rec, **(raw_kw or {}))
    assert api.extract(aid).status_code == 200
    return aid


def _rels(db, **kw):
    q = "SELECT * FROM relations WHERE 1=1" + "".join(f" AND {k}=?" for k in kw)
    return [dict(r) for r in db.execute(q, list(kw.values()))]


def _flags(api, aid, name):
    return next(f for f in api.item(aid)["fields"] if f["name"] == name)["flags"]


def test_duplicate_scan_is_linked_not_catalogued_twice(api, extractor, db):
    a = _load(api, extractor, "base", 2)
    d = _load(api, extractor, "dup", 2)
    rels = _rels(db, type="duplicate_of")
    assert [(r["from_id"], r["to_id"], r["status"]) for r in rels] == [(d, a, "candidate")]    # proposed, not merged
    assert api.item(a)["state"] == api.item(d)["state"] == "IN_REVIEW"                            # both still separate items


def test_later_revision_supersedes_the_earlier_sheet(api, extractor, db):
    a = _load(api, extractor, "base", 1)
    b = _load(api, extractor, "rev", 1, rec_over={"revision": "B"})
    rels = _rels(db, type="supersedes")
    assert [(r["from_id"], r["to_id"]) for r in rels] == [(b, a)]


def test_revision_letter_inside_the_drawing_number_also_counts(api, extractor, db):
    a = _load(api, extractor, "base", 1, raw_kw={"override": {"drawing_no": "D-1107-A"}, "drop": ("revision",)})
    b = _load(api, extractor, "rev", 1, raw_kw={"override": {"drawing_no": "D-1107-B"}, "drop": ("revision",)})
    assert [(r["from_id"], r["to_id"]) for r in _rels(db, type="supersedes")] == [(b, a)]


def test_class_mismatch_between_near_identical_duplicates_goes_to_review(api, extractor, db):
    a = _load(api, extractor, "base", 5)
    c = _load(api, extractor, "classconf", 5, rec_over={"locomotive_class": "M2"})
    assert _rels(db, type="duplicate_of")
    for aid in (a, c):
        assert "class_conflict" in _flags(api, aid, "locomotive_class")
        f = next(x for x in api.item(aid)["fields"] if x["name"] == "locomotive_class")
        assert f["status"] == "needs-info"
        assert aid in {q["archive_id"] for q in api.req("get", "/review/queue").get_json()}      # surfaced, not hidden


def test_same_number_and_revision_but_different_image_is_a_conflict(api, extractor, db):
    a = _load(api, extractor, "base", 12)
    n = _load(api, extractor, "numconf", 12)
    assert _rels(db, type="duplicate_of") == []
    for aid in (a, n):
        assert "same_number_revision_different_image" in _flags(api, aid, "drawing_no")


def test_curator_accepts_or_rejects_proposed_links(api, extractor, db):
    _load(api, extractor, "base", 2)
    _load(api, extractor, "dup", 2)
    rid = _rels(db, type="duplicate_of")[0]["rel_id"]
    assert api.req("post", f"/relations/{rid}/review", role="Viewer", json={"accept": True}).status_code == 403
    r = api.req("post", f"/relations/{rid}/review", role="Curator", json={"accept": True, "reason": "same sheet"})
    assert r.get_json()["status"] == "verified"


def test_unrelated_sheets_are_not_linked(api, extractor, db):
    _load(api, extractor, "base", 0)
    _load(api, extractor, "base", 1)
    assert _rels(db) == []


def test_referenced_but_not_held_drawings_go_on_the_wanted_list(api, extractor):
    _load(api, extractor, "base", 3, rec_over={"xrefs": ["D-1191", "D-9001"]})   # neither is held
    wanted = {w["drawing_no"]: w for w in api.req("get", "/wanted").get_json()}
    assert "D-9001" in wanted and wanted["D-9001"]["status"] == "open"
    assert wanted["D-9001"]["referenced_by"] == ["RA-000001"]


def test_wanted_entry_closes_when_the_drawing_arrives(api, extractor):
    _load(api, extractor, "base", 3, rec_over={"xrefs": ["D-1191", "D-9001"]})
    assert "D-1191" in {w["drawing_no"] for w in api.req("get", "/wanted").get_json()}
    _load(api, extractor, "base", 13)       # D-1191 itself
    w = {x["drawing_no"]: x for x in api.req("get", "/wanted").get_json()}
    assert w["D-1191"]["status"] == "received"
    assert w["D-9001"]["status"] == "open"


def test_wanted_status_and_owner_can_be_updated_by_curator_only(api, extractor):
    _load(api, extractor, "base", 3, rec_over={"xrefs": ["D-9001"]})
    ok = api.req("post", "/wanted/D-9001", role="Curator", json={"owner": "cora", "status": "requested"})
    assert ok.status_code == 200 and ok.get_json()["status"] == "requested"
    assert api.req("post", "/wanted/D-9001", role="Viewer", json={"status": "received"}).status_code == 403
    assert api.req("post", "/wanted/D-9001", role="Curator", json={"status": "bogus"}).status_code == 400


def test_correcting_a_misread_drawing_number_relinks_the_revision(api, extractor, db):
    """A truncated number (real OCR failure: D-1107 read as D-11) hides the revision link until a curator fixes it."""
    a = _load(api, extractor, "base", 1, raw_kw={"override": {"drawing_no": "D-11"}})
    b = _load(api, extractor, "rev", 1, rec_over={"revision": "B"})
    assert _rels(db, type="supersedes") == []                       # not linked while the number is wrong
    assert "drawing_no_format" in _flags(api, a, "drawing_no")      # but the error was flagged for review
    fid = next(f for f in api.item(a)["fields"] if f["name"] == "drawing_no")["field_id"]
    r = api.req("post", f"/fields/{fid}/review", json={"action": "correct", "new_value": "D-1107", "reason": "OCR dropped digits"})
    assert r.status_code == 200
    assert [(x["from_id"], x["to_id"]) for x in _rels(db, type="supersedes")] == [(b, a)]
