"""FR-11, FR-12, NFR-02, NFR-03, NFR-07: verified-only search and cited packages."""
import pytest

from helpers import raw_from_record, record, sheet_png
from roundhouse.packages import TemplateWriter


def load(api, extractor, i, kind="base", verify=True, **over):
    aid = api.register(sheet_png(kind, i), f"{kind}{i}.png")
    extractor.by_id[aid] = raw_from_record(record(i, **over))
    assert api.extract(aid).status_code == 200
    if verify:
        assert api.accept_all(aid)["state"] == "VERIFIED"
    return aid


def ids(res):
    return {r["archive_id"] for r in res}


def search(api, role="Curator", **params):
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    r = api.req("get", f"/search?{qs}", role=role)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def test_candidates_are_hidden_by_default_and_labelled_when_requested(api, extractor):
    ok = load(api, extractor, 1)
    cand = load(api, extractor, 11, verify=False)
    assert ids(search(api, assembly="boiler")) == {ok}                       # 0 unreviewed records in default search
    res = search(api, assembly="boiler", include_candidates="1")
    assert ids(res) == {ok, cand}
    for rec in res:
        for c in rec["citations"]:
            if c["status"] in ("candidate", "needs-info"):
                assert c["label"] == "CANDIDATE — not reviewed"              # 0 unlabelled candidates
    assert next(r for r in res if r["archive_id"] == cand)["contains_candidates"] is True


def test_viewer_cannot_turn_candidates_on(api, extractor):
    load(api, extractor, 1)
    assert api.req("get", "/search?include_candidates=1", role="Viewer").status_code == 403
    assert api.req("get", "/search?assembly=boiler", role="Viewer").status_code == 200


def test_ten_benchmark_queries_return_the_expected_sets(api, extractor):
    picks = [0, 10, 20, 30, 1, 11, 21, 31]
    recs = {i: record(i) for i in picks}
    aid = {i: load(api, extractor, i) for i in picks}
    exp = lambda pred: {aid[i] for i in picks if pred(recs[i])}              # noqa: E731
    cases = [
        (dict(**{"class": "N4"}), exp(lambda r: True)),
        (dict(assembly="boiler"), exp(lambda r: r["assembly"] == "boiler")),
        (dict(assembly="general_arrangement"), exp(lambda r: r["assembly"] == "general_arrangement")),
        (dict(drawing_no="D-1100"), exp(lambda r: r["drawing_no"] == "D-1100")),
        (dict(drawing_no="d-1177"), exp(lambda r: r["drawing_no"] == "D-1177")),
        (dict(**{"class": "N4"}, assembly="boiler"), exp(lambda r: r["assembly"] == "boiler")),
        (dict(**{"class": "M2"}), set()),
        (dict(q="ARRANGEMENT"), exp(lambda r: "ARRANGEMENT" in r["title"])),
        (dict(component="BOILER"), exp(lambda r: "BOILER" in r["title"])),
        (dict(assembly="valve_gear"), set()),
    ]
    assert len(cases) == 10
    for params, expected in cases:
        assert ids(search(api, **params)) == expected, params


def test_drawing_number_search_finds_every_revision_of_a_sheet(api, extractor):
    a = load(api, extractor, 1)
    b = load(api, extractor, 1, kind="rev", revision="B", xrefs=[])
    assert ids(search(api, drawing_no="D-1107")) == {a, b}


def test_package_lists_latest_revision_only_and_cites_every_line(api, extractor):
    old = load(api, extractor, 1)
    new = load(api, extractor, 1, kind="rev", revision="B", xrefs=[])
    other = load(api, extractor, 11)
    r = api.req("post", "/packages", json={"class": "N4", "assembly": "boiler"})
    assert r.status_code == 201
    pkg = r.get_json()
    assert {l["archive_id"] for l in pkg["lines"]} == {new, other}            # superseded sheet excluded
    assert old in {e["archive_id"] for e in pkg["excluded"]}
    for l in pkg["lines"]:                                                    # 100% of lines cited with a region
        assert l["archive_id"].startswith("RA-") and l["region"]["w"] > 0
    assert new in pkg["finding_aid"] and "engineer of record" in pkg["finding_aid"]


def test_package_ignores_unreviewed_candidates(api, extractor):
    load(api, extractor, 1, verify=False)
    pkg = api.req("post", "/packages", json={"class": "N4", "assembly": "boiler"}).get_json()
    assert pkg["lines"] == []


def test_package_reports_gaps_for_unheld_references(api, extractor):
    load(api, extractor, 1, xrefs=["D-9001"])
    pkg = api.req("post", "/packages", json={"class": "N4", "assembly": "boiler"}).get_json()
    assert pkg["gaps"] == [{"drawing_no": "D-9001", "referenced_by": "RA-000001", "kind": "not_held"}]


def test_referenced_but_unverified_sheet_is_a_gap_of_a_different_kind(api, extractor):
    load(api, extractor, 1, xrefs=["D-1177"])
    load(api, extractor, 11, verify=False)                                    # D-1177 held, not yet verified
    pkg = api.req("post", "/packages", json={"class": "N4", "assembly": "boiler"}).get_json()
    assert pkg["gaps"][0]["kind"] == "held_unverified"


def test_only_a_curator_can_create_or_release_a_package(api, extractor):
    load(api, extractor, 1)
    for role in ("Volunteer", "Viewer", "Engineer", "Admin"):
        assert api.req("post", "/packages", role=role, json={"class": "N4", "assembly": "boiler"}).status_code == 403
    pid = api.req("post", "/packages", json={"class": "N4", "assembly": "boiler"}).get_json()["package_id"]
    assert api.req("post", f"/packages/{pid}/release", role="Viewer").status_code == 403
    r = api.req("post", f"/packages/{pid}/release")
    assert r.status_code == 200 and r.get_json()["state"] == "released" and r.get_json()["released_by"] == "cora"
    assert api.item("RA-000001")["state"] == "RELEASED"
    assert api.req("post", f"/packages/{pid}/release").status_code == 409


class InventingWriter:
    def compose(self, cls, asm, lines, gaps):
        return "Set covers D-1107 and also the rare sheet D-4242 held as RA-000099."


def test_citation_check_rejects_a_finding_aid_that_invents_references(app, api, extractor):
    load(api, extractor, 1)
    app.config["FINDING_WRITER"] = InventingWriter()
    r = api.req("post", "/packages", json={"class": "N4", "assembly": "boiler"})
    assert r.status_code == 422
    probs = " ".join(r.get_json()["problems"])
    assert "D-4242" in probs and "RA-000099" in probs
    app.config["FINDING_WRITER"] = TemplateWriter()
    assert api.req("post", "/packages", json={"class": "N4", "assembly": "boiler"}).status_code == 201


def test_release_rechecks_citations_against_the_catalogue(api, extractor, db):
    a = load(api, extractor, 1)
    pid = api.req("post", "/packages", json={"class": "N4", "assembly": "boiler"}).get_json()["package_id"]
    db.execute("UPDATE fields SET status='candidate' WHERE archive_id=? AND name='drawing_no'", (a,))   # tampered after drafting
    db.commit()
    r = api.req("post", f"/packages/{pid}/release")
    assert r.status_code == 422 and "citation check" in r.get_json()["message"]


def test_package_goes_stale_when_a_listed_sheet_is_reopened(api, extractor):
    a = load(api, extractor, 1)
    pid = api.req("post", "/packages", json={"class": "N4", "assembly": "boiler"}).get_json()["package_id"]
    api.req("post", f"/packages/{pid}/release")
    fid = next(f for f in api.item(a)["fields"] if f["name"] == "scale")["field_id"]
    r = api.req("post", f"/fields/{fid}/review", json={"action": "needs_info", "reason": "doubt about scale"})
    assert r.get_json()["item_state"] == "NEEDS_INFO"
    assert api.req("get", f"/packages/{pid}").get_json()["state"] == "stale"
    assert api.req("post", f"/packages/{pid}/release").status_code == 409


def test_accepting_a_supersedes_link_makes_released_packages_stale(api, extractor, db):
    a = load(api, extractor, 1)
    pid = api.req("post", "/packages", json={"class": "N4", "assembly": "boiler"}).get_json()["package_id"]
    api.req("post", f"/packages/{pid}/release")
    load(api, extractor, 1, kind="rev", revision="B", xrefs=[])
    rid = db.execute("SELECT rel_id FROM relations WHERE type='supersedes'").fetchone()[0]
    api.req("post", f"/relations/{rid}/review", json={"accept": True, "reason": "rev B is current"})
    assert api.req("get", f"/packages/{pid}").get_json()["state"] == "stale"
    new_pkg = api.req("post", "/packages", json={"class": "N4", "assembly": "boiler"}).get_json()
    assert a not in {l["archive_id"] for l in new_pkg["lines"]}


def test_viewer_cannot_download_restricted_images_but_can_see_public_ones(api, extractor):
    pub = api.register(sheet_png("base", 1), "pub.png", rights_class="public_domain")
    res = api.register(sheet_png("base", 2), "res.png", rights_class="in_copyright")
    assert api.req("get", f"/items/{pub}/image", role="Viewer").status_code == 200
    assert api.req("get", f"/items/{res}/image", role="Viewer").status_code == 403
    assert api.req("get", f"/items/{res}/image", role="Curator").status_code == 200
