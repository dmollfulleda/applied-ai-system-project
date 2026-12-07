"""Command line: roundhouse init | serve | ingest | fixity | backup."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import ops, pipeline
from .config import RIGHTS_CLASSES, Config
from .db import connect, init_db
from .errors import RoundhouseError
from .extraction import get_extractor
from .preservation import check_fixity


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="roundhouse", description="Roundhouse Archive prototype")
    p.add_argument("--data", help="data directory (default ./var or $ROUNDHOUSE_DATA)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create the data folders and database")
    s = sub.add_parser("serve", help="run the API and workbench")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=5000)
    g = sub.add_parser("ingest", help="register (and optionally extract) every scan in a folder")
    g.add_argument("folder")
    g.add_argument("--source-holder", required=True)
    g.add_argument("--collection", required=True)
    g.add_argument("--rights-statement", required=True)
    g.add_argument("--rights-class", required=True, choices=RIGHTS_CLASSES)
    g.add_argument("--operator", default="cli")
    g.add_argument("--extract", action="store_true", help="also run extraction on each prepared item")
    k = sub.add_parser("ask", help="ask the archive a question (verified records only; prints answer, evidence, steps)")
    k.add_argument("question")
    k.add_argument("--role", default="Curator")
    k.add_argument("--notes", help="folder of .txt/.md collection notes to index as a third source")
    k.add_argument("--json", action="store_true", help="print the full JSON including the step trace")
    ls = sub.add_parser("loco-seed", help="load source-cited locomotive facts as unreviewed candidates")
    ls.add_argument("--file", default="data/locomotives_seed.json")
    ls.add_argument("--accept-for-demo", action="store_true",
                    help="DEMO ONLY: also mark the seed facts verified so a viewer can see them at once; "
                         "use a throwaway data folder, because this skips the curator check on purpose")
    sub.add_parser("fixity", help="recompute every checksum; exit 1 on any mismatch (run weekly)")
    sub.add_parser("backup", help="copy database and masters to the backup folder")
    a = p.parse_args(argv)

    cfg = Config(data_dir=a.data) if a.data else Config()
    cfg.ensure_dirs()
    init_db(cfg.db_path)
    if a.cmd == "init":
        print(f"initialised {cfg.data_dir}")
        return 0
    if a.cmd == "serve":
        from .app import create_app
        create_app(cfg).run(host=a.host, port=a.port)
        return 0
    conn = connect(cfg.db_path)
    try:
        if a.cmd == "fixity":
            problems = check_fixity(cfg, conn)
            print(json.dumps({"mismatches": problems}, indent=2))
            return 1 if problems else 0
        if a.cmd == "loco-seed":
            from . import locomotives as loco
            from .auth import Actor
            cur = Actor("seed-import", "Curator")
            out = loco.load_seed(conn, cur, Path(a.file))
            if a.accept_for_demo:
                n = 0
                for r in conn.execute("SELECT fact_id FROM loco_facts WHERE status='candidate'").fetchall():
                    loco.review_fact(conn, cur, r["fact_id"], "accept", reason="demo data accepted by --accept-for-demo")
                    n += 1
                out["accepted_for_demo"] = n
            print(json.dumps(out))
            return 0
        if a.cmd == "ask":
            from . import ask as ask_mod
            from .auth import Actor
            res = ask_mod.ask(cfg, conn, Actor("cli", a.role), a.question, notes_dir=Path(a.notes) if a.notes else None)
            if a.json:
                print(json.dumps(res, indent=2))
            else:
                print(f"[{res['status']}] confidence {res['confidence']}  intent {res['intent']}")
                print(res["answer"])
                for n in res["notices"]:
                    print("NOTE:", n)
                print("steps:", " > ".join(f"{t['step']}" + (f"({t.get('result') or t.get('rule')})" if t.get("result") or t.get("rule") else "")
                                           for t in res["trace"]))
            return 0
        if a.cmd == "backup":
            print(ops.backup(cfg, conn))
            return 0
        if a.cmd == "ingest":
            extractor = get_extractor(cfg) if a.extract else None
            n_ok = n_skip = 0
            for f in sorted(Path(a.folder).iterdir()):
                if f.suffix.lower() not in {".png", ".tif", ".tiff", ".jpg", ".jpeg", ".pdf"}:
                    continue
                try:
                    item = pipeline.intake(cfg, conn, a.operator, "Volunteer", f.read_bytes(), f.name,
                                           a.source_holder, a.collection, f.stem, a.rights_statement, a.rights_class)
                    line = f"{item['archive_id']} {f.name} -> {item['state']}"
                    if extractor and item["state"] == "PREPARED":
                        r = pipeline.run_extraction(cfg, conn, extractor, item["archive_id"], a.operator, "Curator")
                        line += f" -> {r['state']}"
                    print(line)
                    n_ok += 1
                except RoundhouseError as e:
                    print(f"SKIP {f.name}: {e.code} {e.message}")
                    n_skip += 1
            print(f"{n_ok} registered, {n_skip} skipped")
            return 0
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
