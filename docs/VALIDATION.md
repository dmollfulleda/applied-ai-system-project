# Validation

What was checked, how, what it shows, and what it does not.

## 1. Automated tests

`make test` runs 168 pytest tests (about 45 s). They cover registration and fixity, quality routing, extraction and the rules, review, the authority boundary, relations, search and packages, export and audit, and one end-to-end run with real OCR (skipped if `tesseract` is missing). CI runs them on every push (`.github/workflows/ci.yml`). The mapping to requirements is in `TRACEABILITY.md`.

The scripted demo (`make demo`, transcript in `docs/results/demo_transcript.txt`) walks normal and exception paths: duplicate upload, poor scan, rights-blocked sheet, correction, engineer-only decision, package release, stale package after a late conflict.

## 2. Synthetic-collection measurements

Source: `docs/results/gold_eval.md` (regenerate with `make eval`). Data: 78 sheets from `scripts/make_synthetic_data.py`, seed 4010 (50 base, 8 duplicates, 6 revisions, 10 poor scans, 2 + 2 conflict pairs). The answer key is generated with the sheets.

| Measure | Result | Assignment 2 target |
|---|---|---|
| Poor scans routed to rescan | 10 / 10 | ≥ 9 / 10 |
| Good scans wrongly flagged | 0 / 68 | none stated |
| Drawing number exact match | 96% | ≥ 90% |
| Locomotive class | 100% | ≥ 85% |
| Assembly | 94% | ≥ 85% |
| Fields with a region | 100% | 100% |
| Duplicates linked / revision pairs linked | 8 / 8 · 5 / 6 | links proposed, 0 merged unreviewed |
| Links accepted without a curator | 0 | 0 |
| Conflicts in review queue | 2 / 2 class · 2 / 2 number | every seeded conflict |
| Wanted list | 6 / 6 found, 1 spurious (D-1212) | spot-check |
| Extraction time | mean 0.64 s, max 0.8 s | ≤ 60 s |

### What these numbers do not show

- **The sheets are synthetic.** Clean fonts, a known title-block layout, and I wrote both the generator and the extractor, so they fit each other. Real aged drawings (stains, hand lettering, unusual layouts) will do worse. I would not expect 96% on real sheets.
- **The extractor is Tesseract plus rules, not a generative model.** The Assignment 2 accuracy targets were written for a vision model. Meeting them with OCR on easy data says the pipeline and its checks work; it says nothing about a model.
- **The numbers come after tuning on this same set.** Revision recall went 26% → 98% and scale 68% → 100% after I fixed how OCR lines are grouped, and drawing number went 64% → 96% after I fixed a generator bug that overlapped drawings with the title block. They are not a held-out result.

### Failures that remain (listed, not hidden)

| Sheet | Problem | Caught? |
|---|---|---|
| D-1107, D-1212 | drawing number read as `D-11`, `D-12` (digits lost) | Yes: `drawing_no_format` flag, and the curator must decide the field |
| D-1289, D-1303, D-1408 | assembly guessed from keywords wrongly | Yes: all three carry `low_confidence` |
| one revision pair | not linked | The sheets stay unlinked, so nothing wrong is merged. Cause not investigated (it may be the misread numbers above; not confirmed) |
| D-1212 (wanted list) | spurious entry created from the misread number | The misread number is flagged. After a curator corrects it the revision relinks (`test_correcting_a_misread_drawing_number_relinks_the_revision`); that the spurious wanted entry then disappears is not separately tested |

## 2b. Ask the Archive (added after Assignment 2)

`make eval-ask` runs 75 predefined questions (lookup, listing, history/gaps, free text, no evidence, unreviewed-hidden, guardrails, malformed input, self-check, locomotives) against the real HTTP API. Result: **75/75** ([`results/ask_eval.md`](results/ask_eval.md)); a natural-language retrieval comparison found 0/33 expected records when the question was typed into the old keyword box and 33/33 through Ask.

Limits: synthetic catalogue, scripted (perfect) extraction, questions written by the system's author. The first run scored 54/58 and exposed three defects (gaps question returned nothing; unknown class silently dropped; extra words ignored in listings), which were fixed and covered by regression tests, so 75/75 is not a blind result. A fourth phrasing of the unknown-class defect ("for the ZZ9 class") was found by hand-checking limitations and fixed. Known brittleness is listed in `model_card.md`. The optional text-model answer writer has not been run against a live provider.

## 3. Problems found by running the system (and fixed)

Running the scripted demo, rather than the unit tests, exposed three real defects, each now covered by a regression test in `tests/test_conflict_regressions.py`: a late conflict was ignored on already-approved fields (and left released packages looking current); a package silently picked one of two sheets with the same number and revision, so it now reports a `conflicting_sheets` gap until a curator confirms the link; and there was no way to reject a bad item.

## 4. Not yet validated (needs the author or a real user)

These are required evidence for the project and for the report. I cannot do them.

| Item | Why it matters | Template |
|---|---|---|
| Discovery interview with a real stakeholder (curator, volunteer, or engineer) | Problem Reality (20 points). Assignment 2's interview section is blank. | `docs/validation/discovery_interview.md` |
| Usability session, 3 volunteers (FR-09, NFR-11 ≤ 90 s per title block) | The workbench is untested by any human | `docs/validation/usability_session.md` |
| Timed comparison, manual versus assisted, 20 sheets | Shows whether the tool saves time or only moves the work | `docs/validation/timed_comparison.md` |
| Run on real public-domain drawings | Replaces the synthetic caveat with actual accuracy | add results here |
| Run of the `llm` extractor | Untested; needs network, a key, and checked provider terms | add results here |
| Line-by-line check of 3 packages (FR-12) | Part of the FR-12 evidence | add results here |

Until these exist, the claim is: *the design is implemented, its controls are tested, and its behaviour on synthetic data matches the plan.* It is not: *the tool works for real archives.*
