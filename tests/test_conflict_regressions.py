"""Regressions found by running the end-to-end demo with real OCR output.

1. A conflict found AFTER a curator approved a field used to be flagged but silently ignored.
2. Two verified sheets with the same number and revision were resolved arbitrarily in a package.
3. Item-level rejection existed in the lifecycle but had no way to be triggered.
"""
from helpers import raw_from_record, record, sheet_png

PKG = {"class": "N4", "assembly": "firebox"}          # record(12) and record(2) are N4 firebox sheets


def load(api, extractor, i, kind="base", **over):
    aid = api.register(sheet_png(kind, i), f"{kind}{i}.png")
    extractor.by_id[aid] = raw_from_record(record(i, **over))
    assert api.extract(aid).status_code == 200
    return aid


def approve_everything(api, aid):
    for f in api.item(aid)["fields"]:
        if f["status"] in ("candidate", "needs-info") and f["region"] and not f["superseded_by"]:
            assert api.req("post", f"/fields/{f['field_id']}/review", json={"action": "accept"}).status_code == 200
    return api.item(aid)["state"]


def test_late_conflict_reopens_an_approved_sheet_and_stales_the_released_package(api, extractor):
    a = load(api, extractor, 12)
    assert approve_everything(api, a) == "VERIFIED"
    pid = api.req("post", "/packages", json=PKG).get_json()["package_id"]
    api.req("post", f"/packages/{pid}/release")
    n = load(api, extractor, 12, kind="numconf")                   # same number + revision, different drawing
    for aid in (a, n):
        item = api.item(aid)
        assert item["state"] == "NEEDS_INFO", aid
        dn = next(f for f in item["fields"] if f["name"] == "drawing_no")
        assert dn["status"] == "needs-info" and "same_number_revision_different_image" in dn["flags"]
    assert api.req("get", "/search?drawing_no=D-1184").get_json() == []         # no longer served as verified
    assert api.req("get", f"/packages/{pid}").get_json()["state"] == "stale"


def test_a_curator_decision_on_a_conflict_is_not_reopened_again(api, extractor):
    a = load(api, extractor, 12)
    n = load(api, extractor, 12, kind="numconf")
    assert approve_everything(api, a) == "VERIFIED" and approve_everything(api, n) == "VERIFIED"
    load(api, extractor, 13)                                       # an unrelated arrival must not reopen them
    assert api.item(a)["state"] == api.item(n)["state"] == "VERIFIED"


def test_package_never_picks_between_sheets_with_the_same_number_and_revision(api, extractor):
    a = load(api, extractor, 12)
    n = load(api, extractor, 12, kind="numconf")
    approve_everything(api, a); approve_everything(api, n)
    pkg = api.req("post", "/packages", json=PKG).get_json()
    assert pkg["lines"] == []
    assert {"drawing_no": "D-1184", "referenced_by": None, "kind": "conflicting_sheets"} in pkg["gaps"]
    assert {e["archive_id"] for e in pkg["excluded"]} == {a, n}
    # the curator disposes of the wrong sheet and the right one is packaged
    assert api.req("post", f"/items/{n}/reject", json={"reason": "wrong drawing filed under this number"}).status_code == 200
    pkg2 = api.req("post", "/packages", json=PKG).get_json()
    assert [l["archive_id"] for l in pkg2["lines"]] == [a]
    assert all(g["kind"] != "conflicting_sheets" for g in pkg2["gaps"])      # only ordinary not-held references remain


def test_confirmed_duplicates_collapse_to_one_line_and_unconfirmed_ones_do_not(api, extractor, db):
    a = load(api, extractor, 2)
    d = load(api, extractor, 2, kind="dup")
    approve_everything(api, a); approve_everything(api, d)
    first = api.req("post", "/packages", json=PKG).get_json()
    assert first["lines"] == [] and first["gaps"][0]["kind"] == "conflicting_sheets"     # link not yet confirmed
    rid = db.execute("SELECT rel_id FROM relations WHERE type='duplicate_of'").fetchone()[0]
    api.req("post", f"/relations/{rid}/review", json={"accept": True, "reason": "re-scan of the same sheet"})
    pkg = api.req("post", "/packages", json=PKG).get_json()
    assert [l["archive_id"] for l in pkg["lines"]] == [a]
    assert {"archive_id": d, "reason": "duplicate (accepted link)"} in pkg["excluded"]


def test_rejecting_an_item_removes_it_everywhere_and_keeps_the_master(api, extractor, db):
    a = load(api, extractor, 12)
    approve_everything(api, a)
    pid = api.req("post", "/packages", json=PKG).get_json()["package_id"]
    api.req("post", f"/packages/{pid}/release")
    assert api.req("post", f"/items/{a}/reject", role="Viewer", json={"reason": "x"}).status_code == 403
    assert api.req("post", f"/items/{a}/reject", json={}).status_code == 400
    r = api.req("post", f"/items/{a}/reject", json={"reason": "not a locomotive drawing"})
    assert r.status_code == 200 and r.get_json()["state"] == "REJECTED"
    assert api.req("get", "/search?assembly=firebox").get_json() == []
    assert api.req("get", f"/packages/{pid}").get_json()["state"] == "stale"
    assert api.req("post", f"/items/{a}/reject", json={"reason": "again"}).status_code == 409
    import os
    assert os.path.exists(db.execute("SELECT master_path FROM items WHERE archive_id=?", (a,)).fetchone()[0])
