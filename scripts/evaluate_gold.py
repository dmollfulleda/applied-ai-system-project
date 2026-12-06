#!/usr/bin/env python3
"""Run the real pipeline over the synthetic collection and report what it measured.

    python scripts/make_synthetic_data.py data/synthetic
    python scripts/evaluate_gold.py data/synthetic --out docs/results

This measures the ACTIVE extractor (default: the offline Tesseract baseline) against the
answer key in gold.json. Results on SYNTHETIC sheets are optimistic: fonts are clean and the
layout is known. They show the pipeline behaves as designed; they do not show how a model
performs on real, aged drawings. Re-run on real public-domain sheets before quoting NFR-05.
"""
from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from roundhouse import pipeline, rules  # noqa: E402
from roundhouse.auth import Actor  # noqa: E402
from roundhouse.config import Config  # noqa: E402
from roundhouse.db import connect, init_db  # noqa: E402
from roundhouse.extraction import ASSEMBLIES, get_extractor  # noqa: E402
from roundhouse.review import review_queue  # noqa: E402

FIELDS = ("drawing_no", "title", "railroad_works", "locomotive_class", "date", "revision", "scale",
          "drawn_by", "checked_by", "drawing_type", "assembly")


def active(conn, aid, name):
    return conn.execute("SELECT * FROM fields WHERE archive_id=? AND name=? AND superseded_by IS NULL "
                        "AND status != 'rejected' ORDER BY field_id LIMIT 1", (aid, name)).fetchone()


def pct(n, d):
    return round(100.0 * n / d, 1) if d else 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", nargs="?", default="data/synthetic")
    ap.add_argument("--out", default="docs/results")
    a = ap.parse_args()
    folder = Path(a.folder)
    gold = json.loads((folder / "gold.json").read_text())
    sheets = gold["sheets"]
    work = Path(tempfile.mkdtemp(prefix="rh_eval_"))
    cfg = Config(data_dir=work, retry_backoff=0.0)
    cfg.ensure_dirs()
    init_db(cfg.db_path)
    conn = connect(cfg.db_path)
    extractor = get_extractor(cfg)

    ids: dict[str, str] = {}
    states: dict[str, str] = {}
    secs: list[float] = []
    for s in sheets:
        item = pipeline.intake(cfg, conn, "eval", "Volunteer", (folder / s["file"]).read_bytes(), s["file"],
                               "Synthetic", "Synthetic Collection", s["file"], "synthetic test data", "public_domain")
        ids[s["file"]] = item["archive_id"]
        states[s["file"]] = item["state"]
        if item["state"] == "PREPARED":
            t = time.perf_counter()
            pipeline.run_extraction(cfg, conn, extractor, item["archive_id"], "eval", "Curator")
            secs.append(time.perf_counter() - t)

    out: dict = {"date": date.today().isoformat(), "python": platform.python_version(), "model_id": extractor.model_id,
                 "prompt_version": extractor.prompt_version, "sheets": len(sheets)}

    # FR-02 ------------------------------------------------------------------
    poor = [s for s in sheets if s["kind"] == "poor"]
    good = [s for s in sheets if s["kind"] != "poor"]
    out["fr02"] = {"poor_total": len(poor), "poor_flagged": sum(states[s["file"]] == "RESCAN_NEEDED" for s in poor),
                   "good_total": len(good), "good_wrongly_flagged": sum(states[s["file"]] == "RESCAN_NEEDED" for s in good)}

    # FR-03 / FR-04 / NFR-05 on the 50 base sheets ---------------------------
    base = [s for s in sheets if s["kind"] == "base"]
    per_field = {}
    errors = []
    for name in FIELDS:
        present = correct = flagged_wrong = wrong = with_region = 0
        for s in base:
            row = active(conn, ids[s["file"]], name)
            if row:
                present += 1
                with_region += row["x"] is not None
                truth = str(s[name]).upper() if name != "assembly" and name != "drawing_type" else s[name]
                got = row["value"].upper() if name not in ("assembly", "drawing_type") else row["value"]
                if got == truth:
                    correct += 1
                else:
                    wrong += 1
                    fl = json.loads(row["flags"])
                    flagged_wrong += bool(fl)
                    errors.append((s["file"], name, row["value"], s[name], fl))
        per_field[name] = {"present_pct": pct(present, len(base)), "correct_of_present_pct": pct(correct, present),
                           "correct_of_all_pct": pct(correct, len(base)), "region_pct": pct(with_region, present),
                           "wrong_but_flagged": flagged_wrong, "wrong": wrong}
    out["per_field"] = per_field
    conf = defaultdict(Counter)
    for s in base:
        row = active(conn, ids[s["file"]], "assembly")
        conf[s["assembly"]][row["value"] if row else "(none)"] += 1
    out["assembly_confusion"] = {k: dict(v) for k, v in conf.items()}
    nfr05 = {"drawing_no": (per_field["drawing_no"]["correct_of_all_pct"], 90),
             "locomotive_class": (per_field["locomotive_class"]["correct_of_all_pct"], 85),
             "assembly": (per_field["assembly"]["correct_of_all_pct"], 85)}
    out["nfr05"] = {k: {"measured": v[0], "target": v[1], "met": v[0] >= v[1]} for k, v in nfr05.items()}
    out["errors"] = errors

    # FR-05: transcribed rows exist and carry the label ----------------------
    rows = conn.execute("SELECT * FROM fields WHERE transcribed=1").fetchall()
    out["fr05"] = {"transcribed_rows": len(rows)}

    # FR-06 / FR-08 ----------------------------------------------------------
    rel = {(r["from_id"], r["to_id"], r["type"]): r["status"] for r in conn.execute("SELECT * FROM relations")}
    dups = [s for s in sheets if s["kind"] == "duplicate"]
    revs = [s for s in sheets if s["kind"] == "revision"]
    out["fr06"] = {
        "duplicates_seeded": len(dups),
        "duplicates_linked": sum((ids[s["file"]], ids[s["dup_of"]], "duplicate_of") in rel or
                                 (ids[s["dup_of"]], ids[s["file"]], "duplicate_of") in rel for s in dups),
        "revision_pairs_seeded": len(revs),
        "revision_pairs_linked": sum((ids[s["file"]], ids[s["supersedes"]], "supersedes") in rel for s in revs),
        "relations_total": len(rel), "relations_auto_accepted": sum(v != "candidate" for v in rel.values())}
    expected_links = {(ids[s["file"]], ids[s["dup_of"]]) for s in dups} | {(ids[s["file"]], ids[s["supersedes"]]) for s in revs}
    out["fr06"]["unexpected_links"] = sum(1 for (f, t, typ) in rel if (f, t) not in expected_links and (t, f) not in expected_links
                                          and typ in ("duplicate_of", "supersedes")
                                          and not any(s["kind"].startswith("conflict") and ids[s["file"]] in (f, t) for s in sheets))
    q = review_queue(conn, Actor("eval", "Curator"), include_all=True)
    queued_reasons = defaultdict(list)
    for f in q:
        for fl in f["flags"]:
            if fl in ("class_conflict", "same_number_revision_different_image"):
                queued_reasons[f["archive_id"]].append(fl)
    cA = [s for s in sheets if s["kind"] == "conflict_class"]
    cB = [s for s in sheets if s["kind"] == "conflict_number"]
    out["fr08"] = {"class_conflicts_seeded": len(cA),
                   "class_conflicts_in_queue": sum("class_conflict" in queued_reasons.get(ids[s["file"]], []) for s in cA),
                   "number_conflicts_seeded": len(cB),
                   "number_conflicts_in_queue": sum("same_number_revision_different_image" in queued_reasons.get(ids[s["file"]], []) for s in cB)}

    # FR-07 ------------------------------------------------------------------
    wanted = sorted(r["drawing_no"] for r in conn.execute("SELECT drawing_no FROM wanted WHERE status='open'"))
    exp = gold["expected_wanted"]
    out["fr07"] = {"expected": exp, "found": wanted, "missed": sorted(set(exp) - set(wanted)),
                   "spurious": sorted(set(wanted) - set(exp))}

    # NFR-10 -----------------------------------------------------------------
    out["nfr10"] = {"extract_seconds_mean": round(sum(secs) / len(secs), 2), "extract_seconds_max": round(max(secs), 2),
                    "target_max": 60}
    conn.close()

    outdir = Path(a.out)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "gold_eval.json").write_text(json.dumps(out, indent=2, default=str))
    (outdir / "gold_eval.md").write_text(render_md(out))
    print(render_md(out))
    shutil.rmtree(work, ignore_errors=True)
    return 0


def render_md(o: dict) -> str:
    L = ["# Synthetic-collection evaluation", "",
         f"Run {o['date']} · Python {o['python']} · extractor `{o['model_id']}` / prompt `{o['prompt_version']}` · {o['sheets']} sheets.", "",
         "> **Read this first.** The sheets are generated by `scripts/make_synthetic_data.py` (clean fonts, known layout). "
         "These numbers show the pipeline behaves as designed. They are optimistic and are **not** evidence of "
         "accuracy on real, aged drawings or of a GenAI model's accuracy.", "",
         "## FR-02 legibility / rescan routing", "",
         f"- Poor scans flagged RESCAN_NEEDED: **{o['fr02']['poor_flagged']} / {o['fr02']['poor_total']}** (target ≥ 9 / 10)",
         f"- Good scans wrongly flagged: **{o['fr02']['good_wrongly_flagged']} / {o['fr02']['good_total']}**", "",
         "## FR-03 per-field results on the 50 base sheets", "",
         "| Field | Present % | Correct (of all 50) % | Correct (of present) % | Has region % | Wrong but flagged |",
         "|---|---|---|---|---|---|"]
    for k, v in o["per_field"].items():
        L.append(f"| {k} | {v['present_pct']} | {v['correct_of_all_pct']} | {v['correct_of_present_pct']} | {v['region_pct']} | {v['wrong_but_flagged']} / {v['wrong']} |")
    L += ["", "## NFR-05 targets (assumptions from Assignment 2)", "", "| Field | Measured % | Target % | Met |", "|---|---|---|---|"]
    for k, v in o["nfr05"].items():
        L.append(f"| {k} | {v['measured']} | {v['target']} | {'yes' if v['met'] else 'NO'} |")
    L += ["", "## FR-04 assembly classification (truth → predicted counts)", "", "```"]
    for k, v in sorted(o["assembly_confusion"].items()):
        L.append(f"{k:22s} {v}")
    L += ["```", "", "## FR-06 duplicates and revisions", "",
          f"- Duplicates linked: **{o['fr06']['duplicates_linked']} / {o['fr06']['duplicates_seeded']}**",
          f"- Revision pairs linked: **{o['fr06']['revision_pairs_linked']} / {o['fr06']['revision_pairs_seeded']}**",
          f"- Links accepted without a curator: **{o['fr06']['relations_auto_accepted']}** (must be 0)",
          f"- Unexpected links proposed: {o['fr06']['unexpected_links']}", "",
          "## FR-08 conflicts surfaced in the review queue", "",
          f"- Class conflicts: **{o['fr08']['class_conflicts_in_queue']} / {o['fr08']['class_conflicts_seeded']}**",
          f"- Number conflicts: **{o['fr08']['number_conflicts_in_queue']} / {o['fr08']['number_conflicts_seeded']}**", "",
          "## FR-07 wanted list", "",
          f"- Expected: {', '.join(o['fr07']['expected'])}", f"- Found: {', '.join(o['fr07']['found']) or '—'}",
          f"- Missed: {', '.join(o['fr07']['missed']) or 'none'} · Spurious: {', '.join(o['fr07']['spurious']) or 'none'}", "",
          "## NFR-10 extraction time", "",
          f"- Mean {o['nfr10']['extract_seconds_mean']} s, max {o['nfr10']['extract_seconds_max']} s per sheet (target ≤ {o['nfr10']['target_max']} s)", ""]
    if o["errors"]:
        L += ["## Individual extraction errors on base sheets", "", "| File | Field | Got | Truth | Flags |", "|---|---|---|---|---|"]
        for f, n, got, truth, fl in o["errors"]:
            L.append(f"| {f} | {n} | {got} | {truth} | {', '.join(fl) or '—'} |")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    sys.exit(main())
