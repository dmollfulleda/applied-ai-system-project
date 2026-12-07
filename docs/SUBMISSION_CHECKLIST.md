# Submission checklist

Written against the Final Project brief and grading criteria (Problem Reality 20, Originality 20, Documentation 30, Technical 30).

## Only you can do these

- [ ] **Discovery interview** with a real person who has the problem (archive curator, volunteer, or engineer). Use `docs/validation/discovery_interview.md`. This is the main evidence for Problem Reality; Assignment 2's interview section is still blank.
- [ ] **Usability session**, 3 volunteers, using `docs/validation/usability_session.md` (FR-09, NFR-11).
- [ ] **Timed comparison**, manual versus assisted, 20 sheets, using `docs/validation/timed_comparison.md`.
- [ ] Check 3 packages line by line against the catalogue (FR-12).
- [ ] Read and own `docs/AI_USE_LOG.md`; fill every `TODO(author)`.
- [ ] **Check the locomotive seed facts** against their source pages (`data/locomotives_seed.json`) and accept only what you confirmed; locations and status change.
- [ ] Reword any documentation you cannot defend in your own words. The grading penalises uncoordinated copy-and-paste.
- [ ] If you can: run on a few real public-domain drawings and add the result to `docs/VALIDATION.md`.

## Repository

- [ ] Create the GitHub repo and push. Suggested commit groups (small, each explaining why):
  1. `Preservation core: config, db, audit, intake, write-once masters, fixity`
  2. `Image preparation and quality routing`
  3. `Extraction, rules, and the rights gate`
  4. `Review workbench, escalation, and engineering-authority boundary`
  5. `Relations, wanted list, search, and packages`
  6. `Export, backup, CLI`
  7. `Tests` (or fold each group's tests into its commit)
  8. `Synthetic data, evaluation, demo`
  9. `README, architecture, traceability, validation, AI log, community files`
- [ ] Confirm CI is green on GitHub.
- [ ] Check nothing secret or private is tracked: `git ls-files | grep -E "var/|\.env$|\.db$"` should print nothing.
- [ ] Set your own name/email in git config; replace the copyright line in `LICENSE` if you want a different name.
- [ ] Fresh-clone test: clone to an empty folder, follow the README quick start, confirm `make test` and `make demo` work.

## Prototype and demo

- [ ] Record the demo (screen capture of `make serve` plus the workbench): ingest, a poor scan, a rights-blocked sheet, review and correction, an engineer decision versus a curator attempt (403), search, package release, a late conflict making the package stale. `docs/results/demo_transcript.txt` is a script to follow.
- [ ] Add the link or file name to the report and README.

## Solution Design Report (PDF)

- [ ] Update Assignment 2: state clearly what is **planned** and what is **implemented** (use `ARCHITECTURE.md` deviations table).
- [ ] Add the traceability table (from `TRACEABILITY.md`).
- [ ] Add the GitHub link and the exact run path (`make install`, `make test`, `make demo`, `make serve`).
- [ ] Add the discovery interview and the human-study results; replace the "to be completed" text.
- [ ] State the synthetic-data and OCR-baseline caveats where the accuracy numbers appear.
- [ ] Include AI assistance, rejected or revised output, limitations.

## Presentation and portfolio

- [ ] Slides: problem and stakeholder evidence, design in one picture, demo, validation with caveats, what is not done, AI assistance.
- [ ] Portfolio evidence: repo, report, recording, interview notes, study results.

## Honest-claims check before submitting

Say: the design is implemented, controls are tested, and behaviour on synthetic data matches the plan. Do not say: accurate on real drawings, validated with users, uses a generative model (unless you ran the `llm` extractor and report that result), secure for deployment.


## Applied AI System rubric (Project 4): where each item lives

| Rubric item | Where |
|---|---|
| Base project and original scope | `README.md`, section "Base project and what this extends" |
| Lost-media data bank (locomotive facts, wheel diagram) | `roundhouse/locomotives.py`, `data/locomotives_seed.json`, Locomotives tab, `tests/test_locomotives.py`; README "Two layers"; contribution form and curator queue in the Locomotives tab (`assets/contribute_ui.png`) |
| Substantial AI feature, integrated, functional | `roundhouse/ask.py`; `POST /ask`, workbench Ask tab, `python -m roundhouse ask`; `tests/test_ask.py` |
| Architecture diagram as Mermaid source | `diagrams/architecture.mmd` (PNG in `assets/`) |
| End-to-end demonstration, 2-3 inputs, README sample outputs | `make demo-keep` then `make ask Q="..."`; README "Sample interactions"; `docs/results/demo_transcript.txt` |
| Reliability / evaluation component with markdown examples | `scripts/evaluate_ask.py`, README "Reliability and guardrail examples", `docs/results/ask_eval.md` |
| README: goals, setup, sample I/O | `README.md` |
| Reflection on AI collaboration (accepted / rejected, limitations) | `model_card.md` sections 4-7 |
| Stretch: RAG enhancement (multi-source retrieval, before/after) | three sources in `ask.build_index`; before/after in README and `model_card.md` section 3 |
| Stretch: agentic workflow with saved traces | `ask()` plan/act/check loop; traces in `docs/ai_interactions.md` and `docs/results/ask_traces.json` |
| Stretch: test harness printing a summary | `scripts/evaluate_ask.py` (also run in CI) |
| Stretch: fine-tuning / specialization | **Not done** (no model is trained or tuned; the template writer is not claimed as specialization) |

Before submitting: read and personalise `model_card.md` and `docs/AI_USE_LOG.md` (fill every `TODO(author)` in the AI log), push to the public repo with multiple commits, and confirm the README renders.
