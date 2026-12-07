# Architecture: planned versus built

The design comes from Assignment 2 (Document Intelligence pipeline with a governed catalogue). This page maps each designed component and control to code, and lists where the build differs from the plan.

## Components

| ID | Designed component | Built in | Notes |
|---|---|---|---|
| C1 | Intake | `pipeline.intake`, `POST /items`, `cli ingest` | Requires source holder, collection, rights statement and class. Identical bytes return 409 with the existing Archive ID. |
| C2 | Preservation store | `preservation.py`, `ops.py` | Master copied once, mode 444, SHA-256 recorded. `check_fixity` locks an item on mismatch. `restore_master` refuses a backup whose checksum does not match. |
| C3 | Image prep and quality | `imageprep.py` | Deskew, JPEG access derivative, legibility score, perceptual hash, ppi and lossy-master flags. PDFs rasterised with `pdftoppm`. |
| C4 | Extraction | `extraction.py`, `pipeline.run_extraction` | Pluggable. Default is offline Tesseract plus rules. Optional vision-LLM extractor. Retries 3 times, all-or-nothing. |
| C5 | Rules and consistency | `rules.py` | Drawing-number profile, field checks, duplicates, supersession, conflicts, wanted list. |
| C6 | Catalogue | `catalogue.py`, `db.py` | SQLite. Item state, field status and engineering status are three separate columns. |
| C7 | Review workbench | `review.py`, `escalation.py`, `app.py`, `templates/workbench.html` | Accept, correct, reject, needs-info; manual add; reject item; escalate. |
| C8 | Search | `search.py` | Verified only by default; candidates need a role and are labelled. |
| C9 | Packages | `packages.py` | Latest verified revision per sheet, gaps, finding aid, citation check, curator release. |
| C10 | Audit log | `audit.py`, triggers in `db.py` | Append-only: SQLite triggers refuse UPDATE and DELETE. |
| C11 | Ask the Archive (added after Assignment 2) | `ask.py`, `POST /ask`, `cli ask` | Plan, retrieve (structured search plus TF-IDF over catalogue, relations/wanted list, notes), answer, self-check. Read-only; every call audited; step trace returned. Diagram: `diagrams/architecture.mmd`. |

## Controls

| Control | Where enforced | Test |
|---|---|---|
| K1 rights gate | `pipeline.run_extraction` checks `EXTERNAL_PROCESSING_OK` before any extractor runs; the LLM extractor also refuses to start without `ROUNDHOUSE_PROVIDER_TERMS_OK=1` | `test_rights_gate_keeps_restricted_sheets_away_from_the_model` |
| K2 rules check | `rules.check_field`, `validate_raw` (format, vocabulary, region present, confidence) | `test_low_confidence_illegible_and_format_flags`, `test_assembly_vocabulary_is_enforced` |
| K3 review status | `review.review_field`; an item is VERIFIED only when every title-block field is decided | `test_item_is_verified_only_when_every_title_block_field_is_decided` |
| K4 verified-only release | `search._active`, `packages.create_package` and `release_package` (re-check) | `test_package_ignores_unreviewed_candidates`, `test_release_rechecks_citations_against_the_catalogue` |
| K5 engineering authority | `auth.PERMISSIONS["engineer_decide"] == {"Engineer"}`; `escalation.decide` is the only writer of `engineering_status` | `test_no_other_code_path_writes_engineering_status` and the rest of `test_authority.py` |

## Data flow and state

```mermaid
stateDiagram-v2
    [*] --> REGISTERED
    REGISTERED --> PREPARED: legible
    REGISTERED --> RESCAN_NEEDED: score < 0.6
    PREPARED --> EXTRACTED
    PREPARED --> EXTRACTION_FAILED: 3 attempts failed
    EXTRACTION_FAILED --> EXTRACTED: retry
    EXTRACTED --> IN_REVIEW
    IN_REVIEW --> NEEDS_INFO
    NEEDS_INFO --> IN_REVIEW
    IN_REVIEW --> VERIFIED: all fields decided
    VERIFIED --> RELEASED
    VERIFIED --> IN_REVIEW: late conflict
    RELEASED --> IN_REVIEW: late conflict
    note right of RELEASED
      A curator can reject an item from most states
      (RESCAN_NEEDED can only go there)
    end note
```

(`catalogue.TRANSITIONS` is the authoritative table; illegal changes are refused and tested.)

A field has its own `status` (candidate, verified, corrected, rejected, needs-info) and its own `engineering_status` (not_assessed, pending_engineer, approved_for_use, not_approved). Verifying a field never touches the engineering status.

## Why this is agent-oriented, and where the agent stops

The extractor is the only "agent-like" step: it reads a derivative and proposes structured values. It does not decide anything.

- **Authority:** its output is a candidate with a region and confidence. People verify; only the Engineer role sets engineering status. An extractor that returns an `engineering_status` is ignored (`test_extraction_output_cannot_smuggle_an_engineering_status`).
- **Containment:** it sees only the derivative, never the master, and never a rights-restricted sheet.
- **Auditability:** extractor version and prompt version are stored with each extraction; every state change is logged.
- **Failure handling:** bad or invalid output counts as a failed attempt; after three the item is EXTRACTION_FAILED and no partial record exists.
- **Generated prose:** if an LLM writes a package finding aid, a deterministic citation check rejects any line or reference the catalogue does not support.

## Well-Architected view (short)

| Pillar | What the prototype does | Gap |
|---|---|---|
| Reliability | Retries, all-or-nothing extraction, fixity, restore from backup | No scheduled backup; single process |
| Security | RBAC, rights gate, derivative-only, append-only audit, secrets via env | No real auth, HTTPS or encryption at rest in code |
| Performance | Search under 2 s at 10,000 records (tested); about 0.6 s per sheet with OCR | Synchronous extraction |
| Operational excellence | CLI for init, ingest, fixity, backup; tests in CI; transcript of the demo | No monitoring |
| Cost | Offline default costs nothing; LLM path is opt-in | LLM cost not measured |

## Deviations from the Assignment 2 design

| # | Planned in Assignment 2 | Built | Why / consequence |
|---|---|---|---|
| 1 | FastAPI service | Flask | Smaller dependency set and simple to run for a demo. Same REST surface. |
| 2 | Extraction runs asynchronously (NFR-10) | Synchronous request | Fine at demo scale; a job queue is the next step. The 60 s limit is met (mean 0.64 s). |
| 3 | Vision LLM as the extractor | Tesseract OCR plus rules is the default; the LLM extractor exists behind a flag | Runs offline with no key or provider terms to clear. **Accuracy figures therefore describe the OCR baseline, not a GenAI model.** |
| 4 | Derivative tiles (FR-02) | One deskewed JPEG | Not needed at synthetic-sheet size. |
| 5 | Rights statement per item | Rights statement **and** a rights class (`public_domain`, `permission_granted`, `in_copyright`, `restricted`) | The class is what the K1 gate and the Viewer download rule need. |
| 6 | Lossless master (TIFF or PDF/A) | PNG, TIFF, JPEG and PDF accepted; JPEG masters flagged `lossy_master` | Matches "accepted but flagged"; PDF/A is not checked. |
| 7 | Donor contact data stored separately; HTTPS; encryption at rest; nightly off-site backup | Not implemented in code | Deployment concerns; listed in `SECURITY.md`. |
| 8 | Reject a record (not specified) | `POST /items/<id>/reject` added | The scripted demo showed a bad scan had no way out. |
| 9 | Not specified | A late conflict reopens already-approved fields once, and marks released packages stale | Found while running the demo; regression tests in `test_conflict_regressions.py`. |
| 10 | Not specified | A package never chooses between two sheets with the same number and revision; it reports a `conflicting_sheets` gap | Same origin as 9. |
| 11 | Manual cataloguing | Rights-blocked sheets can be catalogued by hand (`add_field`) | Gives the blocked path a way forward. |
| 12 | (not in Assignment 2) | C11 Ask agent: grounded question answering with guardrails and a self-check | Added for the applied-AI final step. Default answer writer is a template, so it needs no model; an optional text model is wired but never run live. Evaluated by `scripts/evaluate_ask.py` (75 cases). |
| 13 | (not in Assignment 2) | C12 Locomotive facts layer (`locomotives.py`, tables `locomotives` and `loco_facts`): sourced, dated facts about locomotives, Whyte-notation validation and wheel diagram, lost-class flag, sensitive-fact rule, link to drawings by class | Added when the project was reframed as a data bank for lost media. Subjects have a category (steam locomotive, ocean liner, other media), and each category allows its own fact types; existing databases are migrated on start. The table and module keep the name "locomotives" from the first version. Same candidate/verified rule as drawings (K3, K4). Facts need a web source or archive item; there is no image region because most sources are web pages, so the check is "source and as-of date present", not region. Seed facts are from public web pages and enter as candidates. Any role may contribute a fact (candidate until a Curator verifies it); the contributor's "how I know it" note counts as a source. |
