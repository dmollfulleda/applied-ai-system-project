"""FR-13, NFR-01, NFR-10, C10: export round trip, append-only audit, search speed at 10,000 records."""
import json
import sqlite3
import time

import pytest

from helpers import raw_from_record, record, sheet_png
from roundhouse import exporter
from roundhouse.auth import Actor
from roundhouse.config import Config
from roundhouse.db import CATALOGUE_TABLES, connect, init_db


def load(api, extractor, i, kind="base", **over):
    aid = api.register(sheet_png(kind, i), f"{kind}{i}.png")
    extractor.by_id[aid] = raw_from_record(record(i, **over))
    api.extract(aid)
    return aid


def test_export_import_round_trip_loses_no_field(api, extractor, db, tmp_path):
    load(api, extractor, 1)
    load(api, extractor, 1, kind="rev", revision="B", xrefs=[])
    load(api, extractor, 3, xrefs=["D-9001"])
    api.accept_all("RA-000001")
    exported = api.req("get", "/export").get_json()
    cfg2 = Config(data_dir=tmp_path / "restored")
    cfg2.ensure_dirs()
    init_db(cfg2.db_path)
    conn2 = connect(cfg2.db_path)
    counts = exporter.import_json(conn2, json.loads(json.dumps(exported)))
    for t in CATALOGUE_TABLES:
        a = [dict(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY 1")]
        b = [dict(r) for r in conn2.execute(f"SELECT * FROM {t} ORDER BY 1")]
        assert a == b, t
        assert counts[t] == len(a)
    assert counts["fields"] > 20 and counts["relations"] >= 1 and counts["wanted"] >= 1
    conn2.close()


def test_import_refuses_a_non_empty_catalogue(api, extractor, db):
    load(api, extractor, 1)
    data = api.req("get", "/export").get_json()
    from roundhouse.errors import Conflict
    with pytest.raises(Conflict):
        exporter.import_json(db, data)


def test_csv_export_has_a_label_on_every_transcribed_value(api, extractor, db):
    aid = api.register(sheet_png("base", 3), "s.png")
    raw = raw_from_record(record(3), extra_fields=[
        {"name": "part_row", "value": "1|BUSH|2", "region": {"page": 1, "x": .1, "y": .1, "w": .1, "h": .02}, "confidence": .9}])
    extractor.by_id[aid] = raw
    api.extract(aid)
    import csv, io
    rows = list(csv.DictReader(io.StringIO(api.req("get", "/export?format=csv&table=fields").get_data(as_text=True))))
    transcribed = [r for r in rows if r["transcribed"] == "1"]
    assert transcribed and all(r["label"] == "transcribed — not engineering-verified" for r in transcribed)
    js = api.req("get", "/export").get_json()
    assert all(f.get("label") for f in js["tables"]["fields"] if f["transcribed"])


def test_export_requires_curator_or_admin(api):
    for role in ("Volunteer", "Viewer", "Engineer"):
        assert api.req("get", "/export", role=role).status_code == 403
    assert api.req("get", "/export", role="Admin").status_code == 200


def test_audit_log_is_append_only(api, extractor, db):
    load(api, extractor, 1)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE audit SET actor='mallory'")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM audit")


def test_every_state_change_is_logged_with_actor_and_models(api, extractor, db):
    aid = load(api, extractor, 1)
    api.accept_all(aid)
    states = [json.loads(r["detail"])["to"] for r in db.execute(
        "SELECT detail FROM audit WHERE event='state_change' AND entity_id=? ORDER BY id", (aid,))]
    assert states == ["PREPARED", "EXTRACTED", "IN_REVIEW", "VERIFIED"]
    ext = db.execute("SELECT model_id, prompt_version FROM audit WHERE event='extracted' AND entity_id=?", (aid,)).fetchone()
    assert (ext["model_id"], ext["prompt_version"]) == ("scripted-1", "test-v1")
    assert api.req("get", "/audit", role="Viewer").status_code == 403
    assert api.req("get", "/audit", role="Curator").status_code == 200


def test_illegal_state_changes_are_refused(api, extractor):
    aid = api.register(sheet_png("base", 1), "s.png")
    assert api.req("get", "/review/queue").get_json() == []
    r = api.req("post", f"/items/{aid}/extract", role="Volunteer")
    assert r.status_code == 403                                  # volunteers scan, they do not run the model
    extractor.by_id[aid] = raw_from_record(record(1))
    api.extract(aid)
    assert api.extract(aid).status_code == 409                   # already extracted


def test_search_stays_under_two_seconds_with_10000_records(cfg):
    init_db(cfg.db_path)
    conn = connect(cfg.db_path)
    classes, asms = ["N4", "M2", "K1", "H5"], ["boiler", "valve_gear", "frames", "tender", "piping"]
    items, fields = [], []
    for n in range(10_000):
        aid = "RA-%06d" % (n + 1)
        items.append((aid, "Perf", "Perf", str(n), "synthetic", "public_domain", f"{n:064x}", "/x", "x.png", "VERIFIED", "perf", "2026-01-01T00:00:00Z"))
        for name, val in (("drawing_no", f"D-{1000 + n}"), ("title", f"PART {n} {asms[n % 5].upper()} DETAIL"),
                          ("locomotive_class", classes[n % 4]), ("assembly", asms[n % 5]), ("revision", "A")):
            fields.append((aid, name, val, 1, .1, .1, .1, .1, "verified", "curator", "2026-01-01T00:00:00Z"))
    conn.executemany("INSERT INTO items (archive_id,source_holder,collection,accession_no,rights_statement,rights_class,sha256,"
                     "master_path,orig_filename,state,created_by,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", items)
    conn.executemany("INSERT INTO fields (archive_id,name,value,page,x,y,w,h,status,origin,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)", fields)
    conn.commit()
    from roundhouse.search import search
    me = Actor("cora", "Curator")
    queries = [dict(locomotive_class="N4", assembly="boiler"), dict(drawing_no="D-5000"), dict(component="PART 77"),
               dict(q="valve_gear"), dict(assembly="frames")]
    for kw in queries:
        t = time.perf_counter()
        res = search(cfg, conn, me, **kw)
        assert time.perf_counter() - t < 2.0, kw
        assert res, kw
    conn.close()
