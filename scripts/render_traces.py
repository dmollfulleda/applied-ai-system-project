#!/usr/bin/env python3
"""Render docs/results/ask_traces.json (written by evaluate_ask.py) as docs/ai_interactions.md."""
import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
traces = json.loads((root / "docs/results/ask_traces.json").read_text())
md = ["# AI interactions: Ask agent traces", "",
      "Every run of the Ask agent records the steps it took: what it checked, what it planned, which tools it called, "
      "what evidence it retrieved, and whether its own answer passed the self-check. These are the saved traces for "
      "six representative questions, produced by `python scripts/evaluate_ask.py --out docs/results` and rendered by "
      "`python scripts/render_traces.py`. The raw file is [`results/ask_traces.json`](results/ask_traces.json).", "",
      "The agent is deterministic by default (a template writes the answer), so these traces are reproducible byte for "
      "byte. When an optional text model writes the answer, the same trace shows whether the self-check accepted it or "
      "replaced it. The catalogue behind these runs is synthetic.", ""]
for n, t in enumerate(traces, 1):
    md += [f"## {n}. `{t['question']}`", "",
           f"**Outcome:** `{t['status']}` · intent `{t['intent']}` · confidence {t['confidence']}", "",
           "**Answer given to the user:**", "", f"> {t['answer']}", "", "**Steps:**", "",
           "| # | Step | Detail |", "|---|---|---|"]
    for s in t["trace"]:
        detail = {k: v for k, v in s.items() if k not in ("n", "step")}
        md.append(f"| {s['n']} | `{s['step']}` | `{json.dumps(detail, separators=(',', ':'))[:230]}` |")
    md += ["", f"**Evidence cited ({len(t['evidence'])}):** " + (", ".join(
        f"`{e.get('archive_id') or e.get('drawing_no') or e.get('file')}` ({e['source']})" for e in t["evidence"][:8]) or "none")
           + ("…" if len(t["evidence"]) > 8 else ""), ""]
(root / "docs/ai_interactions.md").write_text("\n".join(md) + "\n")
print("wrote docs/ai_interactions.md")
