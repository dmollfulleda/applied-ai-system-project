"""FR-01, NFR-01: registration, write-once masters, fixity, restore."""
import os
import stat
from pathlib import Path

import pytest

from helpers import sheet_png
from roundhouse import ops
from roundhouse.preservation import check_fixity, sha256_file, store_master


def test_intake_registers_every_file_once_with_checksum(api, db):
    ids = [api.register(sheet_png("base", i), f"s{i}.png") for i in range(5)]
    assert len(set(ids)) == 5 and ids[0] == "RA-000001"
    rows = db.execute("SELECT * FROM items").fetchall()
    for r in rows:
        assert sha256_file(Path(r["master_path"])) == r["sha256"]          # recomputed checksum matches
        assert r["source_holder"] and r["rights_statement"]                 # 0 records missing source or rights
        assert not os.access(r["master_path"], os.W_OK) or os.geteuid() == 0
        assert stat.S_IMODE(os.stat(r["master_path"]).st_mode) == 0o444     # read-only master


def test_missing_rights_statement_is_rejected(api):
    r = api.intake(sheet_png("base", 0), rights_statement="  ")
    assert r.status_code == 400 and "rights_statement" in r.get_json()["message"]


def test_identical_file_gets_409_with_existing_id(api):
    first = api.register(sheet_png("base", 0), "a.png")
    r = api.intake(sheet_png("base", 0), "again.png")
    assert r.status_code == 409 and r.get_json()["archive_id"] == first


def test_unsupported_and_corrupt_files(api, db):
    assert api.intake(b"hello", "notes.txt").status_code == 422
    r = api.intake(b"this is not a png", "broken.png")
    assert r.status_code == 422
    assert db.execute("SELECT state FROM items WHERE archive_id=?", (r.get_json()["archive_id"],)).fetchone()[0] == "REJECTED"


def test_master_never_modified_by_preparation(api, db):
    aid = api.register(sheet_png("base", 3))
    row = db.execute("SELECT * FROM items WHERE archive_id=?", (aid,)).fetchone()
    assert row["derivative_path"] != row["master_path"]
    assert sha256_file(Path(row["master_path"])) == row["sha256"]


def test_master_is_write_once(cfg):
    store_master(cfg, "RA-000001", b"abc", "x.png")
    with pytest.raises(FileExistsError):
        store_master(cfg, "RA-000001", b"different", "x.png")


def test_fixity_detects_tampering_locks_item_blocks_export_then_restore(api, db, cfg):
    aid = api.register(sheet_png("base", 0))
    backup = ops.backup(cfg, db)
    row = db.execute("SELECT * FROM items WHERE archive_id=?", (aid,)).fetchone()
    p = Path(row["master_path"])
    os.chmod(p.parent, 0o755); os.chmod(p, 0o644)
    p.write_bytes(p.read_bytes() + b"corruption")                           # silent bit-rot
    problems = check_fixity(cfg, db)
    assert [x["archive_id"] for x in problems] == [aid]
    assert db.execute("SELECT locked FROM items WHERE archive_id=?", (aid,)).fetchone()[0] == 1
    assert api.req("get", "/export", role="Curator").status_code == 409     # fixity re-checked before export
    ops.restore_master(cfg, db, aid, backup)
    assert check_fixity(cfg, db) == []
    assert api.req("get", "/export", role="Curator").status_code == 200
    events = [r["event"] for r in db.execute("SELECT event FROM audit")]
    assert "fixity_mismatch" in events and "master_restored" in events


def test_restore_refuses_a_backup_that_does_not_match(api, db, cfg):
    aid = api.register(sheet_png("base", 0))
    backup = ops.backup(cfg, db)
    bad = backup / "masters" / aid
    f = next(bad.iterdir())
    os.chmod(bad, 0o755); os.chmod(f, 0o644); f.write_bytes(b"x")
    from roundhouse.errors import Conflict
    with pytest.raises(Conflict):
        ops.restore_master(cfg, db, aid, backup)
