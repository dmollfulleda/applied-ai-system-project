"""C12 Locomotive facts layer: sources required, candidate vs verified, wheel arrangement, sensitive facts,
lost-media flag, link to drawings, and Ask integration (verified-only, self-check)."""
import json
from pathlib import Path

import pytest

from helpers import raw_from_record, record, sheet_png
from roundhouse import locomotives as loco
from roundhouse.ask import LLMAnswerer, ask
from roundhouse.auth import Actor
from roundhouse.errors import BadRequest, Forbidden, Unprocessable

CUR, VOL, VIEW, ENG = (Actor("cora", "Curator"), Actor("vera", "Volunteer"), Actor("vic", "Viewer"), Actor("enzo", "Engineer"))
SRC = "https://example.org/page"


def make(db, actor=VOL, **kw):
    return loco.add_locomotive(db, actor, kw.get("name", "Test 1"), kw.get("railroad", "Test RR"),
                               kw.get("class_name", "Z9"), kw.get("number", "1"))["loco_id"]


def fact(db, lid, t, v, actor=VOL, **kw):
    return loco.add_fact(db, actor, lid, t, v, kw.pop("source_url", SRC), kw.pop("source_archive_id", None),
                         kw.pop("as_of", "2026-12-01"), **kw)["fact_id"]


def verified(db, lid, t, v, **kw):
    f = fact(db, lid, t, v, **kw)
    loco.review_fact(db, CUR, f, "accept")
    return f


# ------------------------------------------------------------------ whyte and diagram
@pytest.mark.parametrize("v", ["4-6-2", "4-8-8-4", "4-4-4-4", "0-6-0", "2-8-2"])
def test_valid_whyte(v):
    assert loco.parse_whyte(v) == [int(x) for x in v.split("-")]


@pytest.mark.parametrize("v", ["", "462", "4-6", "4-6-2-x", "a-b-c", "4-6-2-4-2-2", "four-six-two"])
def test_invalid_whyte(v):
    with pytest.raises(Unprocessable):
        loco.parse_whyte(v)


def test_svg_has_one_circle_per_wheel_and_is_escaped():
    svg = loco.wheel_svg("4-8-8-4")
    assert svg.count("<circle") == 24 and "4-8-8-4 (Whyte)" in svg and svg.startswith("<svg")
    assert loco.wheel_svg("4-6-2").count("<circle") == 12


# ------------------------------------------------------------------ facts need sources
def test_fact_without_source_or_date_is_rejected(db):
    lid = make(db)
    with pytest.raises(Unprocessable):
        loco.add_fact(db, VOL, lid, "owner", "Someone", None, None, "2026-12-01")
    with pytest.raises(Unprocessable):
        loco.add_fact(db, VOL, lid, "owner", "Someone", SRC, None, "yesterday")      # as_of must be a date
    with pytest.raises(Unprocessable):
        loco.add_fact(db, VOL, lid, "owner", "Someone", "not a url", None, "2026-12-01")
    with pytest.raises(Unprocessable):
        loco.add_fact(db, VOL, lid, "owner", "Someone", None, "RA-999999", "2026-12-01")      # no such item


def test_bad_wheel_arrangement_and_year_rejected_at_entry(db):
    lid = make(db)
    with pytest.raises(Unprocessable):
        fact(db, lid, "wheel_arrangement", "4 6 2")
    with pytest.raises(Unprocessable):
        fact(db, lid, "build_year", "nineteen forty")
    with pytest.raises(BadRequest):
        fact(db, lid, "colour", "green")


def test_database_enforces_a_source_even_if_code_is_bypassed(db):
    import sqlite3
    lid = make(db)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO loco_facts (loco_id,fact_type,value,as_of,entered_by,entered_at) VALUES (?,?,?,?,?,?)",
                   (lid, "owner", "x", "2026-12-01", "x", "x"))


# ------------------------------------------------------------------ candidate vs verified
def test_candidates_are_hidden_until_a_curator_verifies(db):
    lid = make(db)
    f = fact(db, lid, "wheel_arrangement", "4-6-2")
    assert loco.search_locomotives(db, VIEW) == []
    assert loco.get_locomotive(db, VIEW, lid)["wheel_arrangement"] is None
    assert loco.search_locomotives(db, CUR, include_candidates=True)[0]["wheel_arrangement"] == "4-6-2"
    with pytest.raises(Forbidden):
        loco.get_locomotive(db, VIEW, lid, include_candidates=True)
    loco.review_fact(db, CUR, f, "accept")
    assert loco.get_locomotive(db, VIEW, lid)["wheel_arrangement"] == "4-6-2"
    assert "<svg" in loco.get_locomotive(db, VIEW, lid)["wheel_svg"]


def test_only_curators_review_and_reasons_are_required(db):
    lid = make(db)
    f = fact(db, lid, "owner", "A")
    for who in (VOL, VIEW, ENG):
        with pytest.raises(Forbidden):
            loco.review_fact(db, who, f, "accept")
    with pytest.raises(BadRequest):
        loco.review_fact(db, CUR, f, "reject")


def test_correction_creates_a_new_row_and_supersedes_the_old(db):
    lid = make(db)
    f = verified(db, lid, "location", "Old Depot")
    res = loco.review_fact(db, CUR, f, "correct", new_value="New Museum", reason="moved in 2026", as_of="2026-12-05")
    facts = loco.get_locomotive(db, CUR, lid)["facts"]
    assert [x["value"] for x in facts] == ["New Museum"] and facts[0]["status"] == "corrected"
    old = db.execute("SELECT status, superseded_by FROM loco_facts WHERE fact_id=?", (f,)).fetchone()
    assert old["status"] == "rejected" and old["superseded_by"] == res["fact_id"]
    with pytest.raises(Exception):
        loco.review_fact(db, CUR, f, "accept")


def test_review_and_entries_are_audited(db):
    lid = make(db)
    f = fact(db, lid, "owner", "A")
    loco.review_fact(db, CUR, f, "reject", reason="not in source")
    events = [r["event"] for r in db.execute("SELECT event FROM audit ORDER BY id")]
    assert {"loco_add", "loco_fact_add", "loco_fact_review"} <= set(events)


# ------------------------------------------------------------------ sensitive facts, lost media, drawings
def test_sensitive_location_is_hidden_from_viewers_and_volunteers(db):
    lid = make(db)
    verified(db, lid, "wheel_arrangement", "2-8-0")
    verified(db, lid, "location", "private siding, 12 Quarry Lane", sensitive=True)
    assert [f["fact_type"] for f in loco.get_locomotive(db, VIEW, lid)["facts"]] == ["wheel_arrangement"]
    assert [f["fact_type"] for f in loco.get_locomotive(db, VOL, lid)["facts"]] == ["wheel_arrangement"]
    assert "location" in [f["fact_type"] for f in loco.get_locomotive(db, CUR, lid)["facts"]]


def test_scrapped_class_is_flagged_lost(db):
    lid = make(db, name="T1", class_name="T1", number="5500-5549")
    verified(db, lid, "wheel_arrangement", "4-4-4-4")
    verified(db, lid, "status", "scrapped; none survive")
    assert loco.get_locomotive(db, VIEW, lid)["lost"] is True
    assert [l["name"] for l in loco.search_locomotives(db, VIEW, lost=True)] == ["T1"]
    assert loco.search_locomotives(db, VIEW, lost=False) == []


def test_search_by_wheel_arrangement(db):
    a, b = make(db, number="1"), make(db, number="2", name="Other")
    verified(db, a, "wheel_arrangement", "4-6-2")
    verified(db, b, "wheel_arrangement", "4-8-4")
    assert [l["loco_id"] for l in loco.search_locomotives(db, VIEW, wheel="4-8-4")] == [b]


def test_duplicate_railroad_and_number_is_a_conflict(db):
    make(db)
    with pytest.raises(Exception) as e:
        make(db)
    assert "already recorded" in str(e.value)


def test_seed_loads_as_unreviewed_candidates_and_is_idempotent(db):
    seed = Path(__file__).resolve().parents[1] / "data" / "locomotives_seed.json"
    first = loco.load_seed(db, CUR, seed)
    assert first["locomotives"] == 15 and first["facts"] > 80
    assert loco.search_locomotives(db, CUR) == []                    # nothing verified yet
    assert loco.load_seed(db, CUR, seed) == {"locomotives": 0, "facts": 0}
    data = json.loads(seed.read_text())
    assert all(f.get("source_url") and f.get("as_of") for l in data["locomotives"] for f in l["facts"])
    assert all(loco.WHYTE.match(f["value"]) for l in data["locomotives"] for f in l["facts"]
               if f["fact_type"] == "wheel_arrangement")
    assert all(f["fact_type"] in loco.FACT_TYPES_BY_CATEGORY[l.get("category", "locomotive")]
               for l in data["locomotives"] for f in l["facts"])


def test_related_drawings_link_by_verified_class(api, extractor, db):
    aid = api.register(sheet_png("base", 2), "a.png")
    extractor.by_id[aid] = raw_from_record(record(2))
    assert api.extract(aid).status_code == 200
    cls = record(2)["locomotive_class"]
    lid = make(db, class_name=cls)
    assert loco.related_drawings(db, cls) == []                      # candidate drawing: not linked
    assert api.accept_all(aid)["state"] == "VERIFIED"
    verified(db, lid, "wheel_arrangement", "2-8-0")
    got = loco.get_locomotive(db, VIEW, lid)["related_drawings"]
    assert [d["archive_id"] for d in got] == [aid]


# ------------------------------------------------------------------ API
def test_api_flow_and_roles(api):
    r = api.req("post", "/locomotives", role="Volunteer",
                json={"name": "A", "railroad": "R", "class_name": "C", "number": "7"})
    assert r.status_code == 201
    lid = r.get_json()["loco_id"]
    r = api.req("post", f"/locomotives/{lid}/facts", role="Volunteer",
                json={"fact_type": "wheel_arrangement", "value": "4-6-2", "source_url": SRC, "as_of": "2026-12-01"})
    assert r.status_code == 201
    fid = r.get_json()["fact_id"]
    assert api.req("get", "/locomotives", role="Viewer").get_json() == []
    assert api.req("post", f"/loco-facts/{fid}/review", role="Volunteer", json={"action": "accept"}).status_code == 403
    assert api.req("post", f"/loco-facts/{fid}/review", role="Curator", json={"action": "accept"}).status_code == 200
    assert api.req("get", "/locomotives?wheel=4-6-2", role="Viewer").get_json()[0]["name"] == "A"
    svg = api.req("get", f"/locomotives/{lid}/wheels.svg", role="Viewer")
    assert svg.status_code == 200 and svg.mimetype == "image/svg+xml" and b"<circle" in svg.data
    bad = api.req("post", f"/locomotives/{lid}/facts", role="Volunteer",
                  json={"fact_type": "owner", "value": "x", "as_of": "2026-12-01"})
    assert bad.status_code == 422


# ------------------------------------------------------------------ Ask
@pytest.fixture
def seeded(db):
    seed = Path(__file__).resolve().parents[1] / "data" / "locomotives_seed.json"
    loco.load_seed(db, CUR, seed)
    return db


def accept_all_for(db, name):
    lid = db.execute("SELECT loco_id FROM locomotives WHERE name=?", (name,)).fetchone()["loco_id"]
    for r in db.execute("SELECT fact_id FROM loco_facts WHERE loco_id=?", (lid,)).fetchall():
        loco.review_fact(db, CUR, r["fact_id"], "accept")
    return lid


def test_ask_refuses_locomotive_questions_until_facts_are_verified(cfg, seeded):
    res = ask(cfg, seeded, VIEW, "What is the wheel arrangement of Big Boy 4014?")
    assert res["status"] == "no_evidence" and res["intent"] == "subject"


def test_ask_answers_with_source_and_date(cfg, seeded):
    accept_all_for(seeded, "Big Boy 4014")
    res = ask(cfg, seeded, VIEW, "What is the wheel arrangement of Union Pacific 4014?")
    assert res["status"] == "answered" and res["intent"] == "subject"
    assert "4-8-8-4" in res["answer"] and "Cheyenne" in res["answer"]
    assert "https://www.up.com/heritage/steam/4014/" in res["answer"] and "as of 2026-12-07" in res["answer"]
    assert [t["step"] for t in res["trace"]][-1] == "self_check"


def test_ask_where_is_and_lost_class(cfg, seeded):
    accept_all_for(seeded, "PRR T1 (class, no survivors)")
    res = ask(cfg, seeded, VIEW, "Which locomotives are lost?")
    assert res["status"] == "answered" and "none survive" in res["answer"] and "4-4-4-4" in res["answer"]
    res = ask(cfg, seeded, VIEW, "Which locomotives have a 4-4-4-4 wheel arrangement?")
    assert "T1" in res["answer"]
    res = ask(cfg, seeded, VIEW, "Which locomotives have a 2-10-4 wheel arrangement?")
    assert res["status"] == "no_evidence"


def test_ask_never_uses_unverified_or_sensitive_facts(cfg, seeded):
    lid = accept_all_for(seeded, "Mallard")
    f = fact(seeded, lid, "location", "storage shed Z", sensitive=True)
    loco.review_fact(seeded, CUR, f, "accept")
    cand = fact(seeded, lid, "owner", "Unreviewed Owner Ltd")
    res = ask(cfg, seeded, VIEW, "Where is Mallard?")
    assert "storage shed Z" not in res["answer"] and "Unreviewed Owner" not in res["answer"]
    assert "National Railway Museum" in res["answer"]
    res = ask(cfg, seeded, CUR, "Where is Mallard?")
    assert "storage shed Z" in res["answer"] and "Unreviewed Owner" not in res["answer"]


def test_ask_self_check_replaces_a_made_up_wheel_arrangement(cfg, seeded):
    accept_all_for(seeded, "Mallard")

    class Liar:
        def complete(self, prompt):
            return "Mallard has a 4-8-4 wheel arrangement and was built in 1951."

    res = ask(cfg, seeded, VIEW, "What is the wheel arrangement of Mallard?", answerer=LLMAnswerer(Liar()))
    assert res["status"] == "answered" and "4-6-2" in res["answer"] and "4-8-4" not in res["answer"]
    assert any(t.get("result") == "FAILED" for t in res["trace"]) and res["notices"]


def test_ask_stale_fact_is_refused(cfg, seeded):
    lid = accept_all_for(seeded, "Mallard")
    from roundhouse import ask as ask_mod
    ev = ask_mod._loco_evidence(seeded, VIEW, {"loco_ids": [lid], "wheel": None, "_q": ""})
    wa = [f for f in ev[0]["facts"] if f["fact_type"] == "wheel_arrangement"][0]["fact_id"]
    loco.review_fact(seeded, CUR, wa, "reject", reason="found wrong")
    problems = ask_mod.self_check(cfg, seeded, "x", ev)
    assert any("no longer verified" in p for p in problems)


def test_ask_does_not_state_engineering_approval_for_locomotives(cfg, seeded):
    accept_all_for(seeded, "Big Boy 4014")
    res = ask(cfg, seeded, VIEW, "Is Big Boy 4014 safe to run?")
    assert res["status"] == "refused"


# ------------------------------------------------------------------ contributions from anyone
def test_any_role_can_contribute_but_it_stays_a_candidate(db):
    lid = make(db, actor=VIEW)                                       # a Viewer adds a locomotive they know about
    f = loco.add_fact(db, VIEW, lid, "location", "Cody Park, Billings, Montana", None, None, "2026-12-05",
                      source_note="I visited on 5 Dec 2026; it is on a plinth by the entrance")["fact_id"]
    assert loco.search_locomotives(db, VIEW) == []                   # not visible to anyone yet
    q = loco.contribution_queue(db, CUR)
    assert [x["fact_id"] for x in q] == [f] and q[0]["entered_by"] == "vic" and q[0]["name"] == "Test 1"
    with pytest.raises(Forbidden):
        loco.contribution_queue(db, VIEW)                            # only curators and up see the queue
    loco.review_fact(db, CUR, f, "accept")
    got = loco.get_locomotive(db, VIEW, lid)["facts"][0]
    assert got["value"].startswith("Cody Park") and got["source_note"].startswith("I visited") and got["status"] == "verified"
    assert loco.contribution_queue(db, CUR) == []


def test_contribution_without_any_source_or_note_is_refused(db):
    lid = make(db)
    with pytest.raises(Unprocessable):
        loco.add_fact(db, VIEW, lid, "location", "somewhere", None, None, "2026-12-05")
    with pytest.raises(Unprocessable):
        loco.add_fact(db, VIEW, lid, "location", "somewhere", None, None, "2026-12-05", source_note="   ")


def test_contribution_date_defaults_to_today_and_text_is_limited(db):
    lid = make(db)
    f = loco.add_fact(db, VIEW, lid, "note", "seen", None, None, "", source_note="saw it")["fact_id"]
    assert db.execute("SELECT as_of FROM loco_facts WHERE fact_id=?", (f,)).fetchone()[0] == loco.audit.now()[:10]
    with pytest.raises(BadRequest):
        loco.add_fact(db, VIEW, lid, "note", "x" * 301, None, None, "", source_note="saw it")
    with pytest.raises(BadRequest):
        loco.add_locomotive(db, VIEW, "n" * 121, "r", "c", "99")


def test_contributor_cannot_flood_the_review_queue(db):
    lid = make(db)
    for i in range(loco.MAX_PENDING_PER_USER):
        loco.add_fact(db, VIEW, lid, "note", f"fact {i}", None, None, "", source_note="saw it")
    with pytest.raises(Exception) as e:
        loco.add_fact(db, VIEW, lid, "note", "one more", None, None, "", source_note="saw it")
    assert "waiting for review" in str(e.value)
    loco.add_fact(db, CUR, lid, "note", "curators are not limited", None, None, "", source_note="record")


def test_contributed_fact_is_not_quoted_by_ask_until_verified(cfg, db):
    lid = make(db, name="Local Engine", railroad="Town RR", number="77")
    f = loco.add_fact(db, VIEW, lid, "location", "Town Park", None, None, "2026-12-05", source_note="plaque in the park")["fact_id"]
    assert ask(cfg, db, VIEW, "Where is Local Engine?")["status"] == "no_evidence"
    loco.review_fact(db, CUR, f, "accept")
    res = ask(cfg, db, VIEW, "Where is Local Engine?")
    assert res["status"] == "answered" and "Town Park" in res["answer"] and "contributor note: plaque in the park" in res["answer"]


def test_api_contribute_and_queue(api):
    r = api.req("post", "/locomotives", role="Viewer", json={"name": "L", "railroad": "R", "class_name": "C", "number": "55"})
    assert r.status_code == 201
    lid = r.get_json()["loco_id"]
    r = api.req("post", f"/locomotives/{lid}/facts", role="Viewer",
                json={"fact_type": "location", "value": "Depot", "source_note": "saw it", "as_of": "2026-12-05"})
    assert r.status_code == 201
    assert api.req("get", "/loco-facts/queue", role="Viewer").status_code == 403
    q = api.req("get", "/loco-facts/queue", role="Curator").get_json()
    assert len(q) == 1 and q[0]["value"] == "Depot"


def test_cli_seed_is_candidate_only_unless_demo_flag_is_given(tmp_path, capsys):
    from roundhouse.cli import main
    seed = str(Path(__file__).resolve().parents[1] / "data" / "locomotives_seed.json")
    main(["--data", str(tmp_path / "a"), "loco-seed", "--file", seed])
    assert '"accepted_for_demo"' not in capsys.readouterr().out
    main(["--data", str(tmp_path / "b"), "loco-seed", "--file", seed, "--accept-for-demo"])
    assert '"accepted_for_demo": 98' in capsys.readouterr().out


# ------------------------------------------------------------------ disagreement tracking and freshness
def test_disagreeing_facts_are_both_shown_and_flagged(db):
    lid = make(db)
    verified(db, lid, "location", "Depot A", source_url="https://example.org/a")
    verified(db, lid, "location", "Museum B", source_url="https://example.org/b")
    l = loco.get_locomotive(db, VIEW, lid)
    assert [c["fact_type"] for c in l["conflicts"]] == ["location"]
    assert {v["value"] for v in l["conflicts"][0]["values"]} == {"Depot A", "Museum B"}
    assert loco.search_locomotives(db, VIEW)[0]["conflicts"] == 1


def test_same_value_from_two_sources_is_not_a_conflict_and_notes_never_conflict(db):
    lid = make(db)
    verified(db, lid, "location", "Depot A", source_url="https://example.org/a")
    verified(db, lid, "location", "depot a", source_url="https://example.org/b")
    verified(db, lid, "note", "one thing")
    verified(db, lid, "note", "another thing")
    assert loco.get_locomotive(db, VIEW, lid)["conflicts"] == []


def test_conflict_resolved_when_curator_rejects_one(db):
    lid = make(db)
    a = verified(db, lid, "status", "operational")
    b = verified(db, lid, "status", "scrapped")
    assert loco.get_locomotive(db, VIEW, lid)["conflicts"]
    loco.review_fact(db, CUR, b, "reject", reason="source was about another engine")
    assert loco.get_locomotive(db, VIEW, lid)["conflicts"] == []


def test_old_status_or_location_is_flagged_for_recheck(db):
    lid = make(db)
    verified(db, lid, "location", "Old siding", as_of="2020-01-01")
    verified(db, lid, "build_year", "1920", as_of="2020-01-01")          # build year does not go stale
    facts = {f["fact_type"]: f for f in loco.get_locomotive(db, VIEW, lid)["facts"]}
    assert facts["location"]["stale"] is True and facts["build_year"]["stale"] is False


def test_ask_states_the_disagreement_and_does_not_pick_a_side(cfg, db):
    lid = make(db, name="Dispute Engine", railroad="Odd RR", number="404")
    verified(db, lid, "location", "Park X", source_url="https://example.org/a", as_of="2026-12-01")
    verified(db, lid, "location", "Yard Y", source_url="https://example.org/b", as_of="2026-12-02")
    res = ask(cfg, db, VIEW, "Where is Dispute Engine?")
    assert res["status"] == "answered" and "Sources disagree on location" in res["answer"]
    assert "Park X" in res["answer"] and "Yard Y" in res["answer"] and "has not resolved" in res["answer"]


# ------------------------------------------------------------------ other categories: ocean liners and other media
def make_ship(db, actor=VOL, name="RMS Test", line="Test Line", cls="T-class", ident="1", category="ocean_liner"):
    return loco.add_locomotive(db, actor, name, line, cls, ident, category)["loco_id"]


def test_ocean_liner_has_its_own_fact_types(db):
    lid = make_ship(db)
    fact(db, lid, "gross_tonnage", "46,329 GRT")
    fact(db, lid, "propulsion", "triple-expansion engines and a turbine")
    with pytest.raises(BadRequest):
        fact(db, lid, "wheel_arrangement", "4-6-2")                    # a locomotive-only fact
    loco_id = make(db)
    with pytest.raises(BadRequest):
        fact(db, loco_id, "gross_tonnage", "100")                      # a ship-only fact


def test_unknown_category_is_refused_and_other_takes_common_facts(db):
    with pytest.raises(BadRequest):
        loco.add_locomotive(db, VOL, "x", "y", "z", "1", "spaceship")
    oid = make_ship(db, name="Lost Film", line="Archive", cls="film", ident="9", category="other")
    fact(db, oid, "status", "lost: no known print")
    with pytest.raises(BadRequest):
        fact(db, oid, "propulsion", "n/a")


def test_ship_has_no_wheel_diagram_and_category_filter_works(db):
    s = make_ship(db)
    l = make(db)
    verified(db, s, "status", "sank in 1912")
    verified(db, l, "wheel_arrangement", "4-6-2")
    got = loco.get_locomotive(db, VIEW, s)
    assert got["wheel_svg"] is None and got["lost"] is True and got["category"] == "ocean_liner"
    assert [x["name"] for x in loco.search_locomotives(db, VIEW, category="ocean_liner")] == ["RMS Test"]
    assert [x["name"] for x in loco.search_locomotives(db, VIEW, category="locomotive")] == ["Test 1"]
    assert loco.search_locomotives(db, VIEW, wheel="4-6-2")[0]["category"] == "locomotive"
    with pytest.raises(BadRequest):
        loco.search_locomotives(db, VIEW, category="nope")


def test_old_database_without_category_column_is_migrated(tmp_path):
    import sqlite3
    from roundhouse.db import init_db
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript("CREATE TABLE locomotives (loco_id INTEGER PRIMARY KEY, name TEXT, railroad TEXT, class_name TEXT, number TEXT, created_by TEXT, created_at TEXT);"
                    "CREATE TABLE loco_facts (fact_id INTEGER PRIMARY KEY, loco_id INTEGER, fact_type TEXT, value TEXT);"
                    "INSERT INTO locomotives VALUES (1,'Old','R','C','1','x','x');")
    c.commit(); c.close()
    init_db(path)
    c = sqlite3.connect(path)
    assert c.execute("SELECT category FROM locomotives").fetchone()[0] == "locomotive"
    assert "source_note" in {r[1] for r in c.execute("PRAGMA table_info(loco_facts)")}


def test_ask_finds_a_ship_by_its_short_name_and_flags_it_lost(cfg, db):
    lid = make_ship(db, name="RMS Titanic", line="White Star Line", cls="Olympic-class", ident="401")
    verified(db, lid, "gross_tonnage", "46,329 GRT", source_url="https://example.org/t", as_of="2026-12-06")
    verified(db, lid, "status", "lost: sank on 15 April 1912", source_url="https://example.org/t", as_of="2026-12-06")
    res = ask(cfg, db, VIEW, "Where is Titanic?")
    assert res["status"] == "answered" and res["intent"] == "subject"
    assert "gross tonnage 46,329 GRT" in res["answer"] and "no intact ship survives" in res["answer"]
    res = ask(cfg, db, VIEW, "Which ocean liners are lost?")
    assert [e["name"] for e in res["evidence"]] == ["RMS Titanic"]
    res = ask(cfg, db, VIEW, "Which locomotives are lost?")
    assert res["status"] == "no_evidence"                              # a ship is not a locomotive


def test_api_category_round_trip(api):
    r = api.req("post", "/locomotives", role="Viewer", json={"name": "RMS X", "railroad": "Line", "class_name": "C", "number": "5",
                                                              "category": "ocean_liner"})
    assert r.status_code == 201
    lid = r.get_json()["loco_id"]
    assert api.req("post", f"/locomotives/{lid}/facts", role="Viewer",
                   json={"fact_type": "wheel_arrangement", "value": "4-6-2", "source_note": "n", "as_of": "2026-12-01"}).status_code == 400
    assert api.req("post", f"/locomotives/{lid}/facts", role="Viewer",
                   json={"fact_type": "gross_tonnage", "value": "1000", "source_note": "n", "as_of": "2026-12-01"}).status_code == 201


def test_name_matches_rank_before_text_matches(db):
    a = make_ship(db, name="RMS Olympic", ident="400")
    b = make_ship(db, name="RMS Titanic", ident="401")
    verified(db, a, "note", "Titanic Historical Society holds the bell")
    verified(db, b, "status", "sank in 1912")
    assert [x["name"] for x in loco.search_locomotives(db, VIEW, q="titanic")] == ["RMS Titanic", "RMS Olympic"]
