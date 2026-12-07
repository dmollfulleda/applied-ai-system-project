# Traceability: requirement → code → test → status

Requirement IDs and expected evidence come from Assignment 2. **Status** has three values:

- **Implemented and tested**: code exists and an automated test passes (`make test`, 168 tests).
- **Measured on synthetic data**: also measured by `make eval`; the number is not evidence about real drawings.
- **Not done / needs a person**: not built, or needs a study that only the author can run.

| Req | Behaviour | Code | Tests | Status |
|---|---|---|---|---|
| FR-01 | Register scan with source, rights, operator; Archive ID; master + SHA-256 | `pipeline.intake`, `preservation.store_master` | `test_preservation.py` (intake, missing rights, duplicate 409, bad files) | Implemented and tested |
| FR-02 | Deskewed derivative; legibility 0–1; rescan routing | `imageprep.py` | `test_quality.py` | Measured on synthetic data: 10/10 poor flagged, 0/68 false. **Tiles not built** |
| FR-03 | Title-block fields as candidates with region and confidence | `extraction.py`, `rules.validate_raw` | `test_extraction.py` | Measured on synthetic data (see `docs/results/gold_eval.md`) |
| FR-04 | Drawing type and assembly proposal | `extraction.py` (keyword rules) | `test_assembly_vocabulary_is_enforced` | Measured on synthetic data: 94% |
| FR-05 | Parts and dimensions transcribed and labelled | `extraction.py`, `catalogue.field_dict` | `test_parts_and_dimensions_are_labelled_transcribed`, `test_csv_export_has_a_label_on_every_transcribed_value` | Implemented and tested |
| FR-06 | Duplicates and revision lineage proposed, never merged unreviewed | `rules.detect_relations` | `test_relations.py` | Measured on synthetic data: 8/8 duplicates, 5/6 revisions, 0 auto-accepted |
| FR-07 | Referenced drawings not held → wanted list | `rules.refresh_wanted`, `GET/POST /wanted` | `test_referenced_but_not_held_drawings_go_on_the_wanted_list` and 2 more | Measured on synthetic data: 6/6 found, 1 spurious |
| FR-08 | Conflicts surfaced as needs-info | `rules.detect_relations` | `test_class_mismatch…`, `test_same_number_and_revision…`, `test_conflict_regressions.py` | Measured on synthetic data: 2/2 class, 2/2 number |
| FR-09 | Workbench: field beside crop; accept/correct/reject/needs-info; actor, time, reason | `review.py`, `templates/workbench.html`, `GET /fields/<id>/crop` | `test_review.py` | Behaviour tested. **Usability session with 3 volunteers not done** |
| FR-10 | Escalate to engineer; only Engineer sets engineering status | `escalation.py`, `auth.py` | `test_authority.py` (7 tests) | Implemented and tested |
| FR-11 | Verified-only search; candidates opt-in and labelled | `search.py` | `test_search_packages.py` (candidates, ten benchmark queries, viewer) | Implemented and tested |
| FR-12 | Package: latest verified revisions, gaps, finding aid, every line cited, curator release | `packages.py` | `test_search_packages.py`, `test_conflict_regressions.py` | Implemented and tested. Packages checked line by line by the author: **not done** |
| FR-13 | Export catalogue and audit as CSV/JSON; import round trip | `exporter.py` | `test_export_audit_perf.py` | Implemented and tested |
| NFR-01 | Masters byte-identical, write-once, weekly fixity and fixity before export | `preservation.py`, `cli fixity` | `test_master_is_write_once`, `test_fixity_detects_tampering…` | Implemented and tested. Weekly schedule is the operator's job |
| NFR-02 | Every field and package line traceable to Archive ID and region; no region, no verify | `review.py`, `packages.citation_check` | `test_field_without_region_cannot_be_verified`, `test_field_without_region_is_rejected_automatically…`, package citation tests | Implemented and tested |
| NFR-03 | One status per field; no unverified data in default search or released packages | `catalogue.py`, `search.py`, `packages.py` | `test_candidates_are_hidden_by_default…`, `test_package_ignores_unreviewed_candidates` | Implemented and tested |
| NFR-04 | No system or AI function can set engineering status | `escalation.py` | `test_no_other_code_path_writes_engineering_status`, `test_extraction_output_cannot_smuggle…` | Implemented and tested |
| NFR-05 | Accuracy targets; confidence < 0.80 routed to review | `config.py`, `rules.check_field` | `test_low_confidence_illegible_and_format_flags` | Targets met **on synthetic data with the OCR baseline only** (96 / 100 / 94 %) |
| NFR-06 | Model sees derivative only; model, prompt, parameters stored | `pipeline.run_extraction`, `extraction.py` | `test_model_only_ever_sees_the_derivative`, `test_every_state_change_is_logged_with_actor_and_models` | Implemented and tested. Provider terms are a flag, not verified |
| NFR-07 | Rights statement; restricted items not sent out; Viewer cannot download them | `pipeline.py`, `search.can_view_image` | `test_rights_gate…`, `test_viewer_cannot_download_restricted_images…` | Implemented and tested |
| NFR-08 | Roles; donor data separate; HTTPS; encryption at rest | `auth.py` | role tests across files | Roles implemented and tested (header identity only). **Donor separation, HTTPS, encryption, real auth not done** |
| NFR-09 | Retry 3 times then EXTRACTION_FAILED, no partial record; nightly backup, one off-site copy | `pipeline.run_extraction`, `ops.backup` | `test_failed_attempts_retry_three_times…`, `test_invalid_json_counts_as_a_failed_attempt…` | Retry tested. Backup command exists; **schedule and off-site copy not done** |
| NFR-10 | Search ≤ 2 s at 10,000 records; extraction ≤ 60 s, asynchronous | `search.py` | `test_search_stays_under_two_seconds_with_10000_records` | Search tested. Extraction ≤ 60 s met (mean 0.64 s) but **synchronous, not asynchronous** |
| NFR-11 | Verify a title block in ≤ 90 s with 3 volunteers; text ≥ 12 px; zoomable crop | `templates/workbench.html` | none | **Not measured.** Needs the usability session |
| NFR-12 | Lossless masters; < 300 ppi accepted but flagged | `imageprep.py` | `test_good_scans_pass_and_low_ppi_is_flagged`, `test_lossy_master_is_accepted_but_flagged` | Implemented and tested |

## Added after Assignment 2: Ask the Archive

New requirement **FR-14** (not in Assignment 2): *answer plain-language questions from verified records only, cite the sources, refuse rather than guess, never state engineering approval.*

| Req | Behaviour | Code | Tests | Status |
|---|---|---|---|---|
| FR-14 | Plan, retrieve, answer, self-check; verified-only evidence; refusal on no evidence, injection, write and approval requests; trace and audit | `ask.py`, `POST /ask`, `cli ask`, workbench Ask tab | `tests/test_ask.py` (32 tests) | Implemented and tested; 75/75 on `scripts/evaluate_ask.py` (synthetic data, author-written questions, not a blind test) |

It reuses NFR-02 (every cited record keeps its region), NFR-03 (no unreviewed data), NFR-04 (no approval claim; no write path) and NFR-07 (locked records are not quoted).

## Added after Assignment 2: locomotive facts (data bank for lost media)

New requirement **FR-15** (not in Assignment 2): *store sourced, dated facts about lost and at-risk subjects in three categories (steam locomotive, ocean liner, other media) with category-specific fact types (location, builder, year, owner, status; wheel arrangement for locomotives; propulsion and gross tonnage for liners); show the wheel arrangement; flag classes with no survivors; keep every fact a candidate until a curator verifies it; hide sensitive locations from other roles; keep conflicting values visible and flagged, mark old status and location facts for re-checking; let any user contribute facts (with a source link or a note on how they know) that wait for curator review.*

| Req | Behaviour | Code | Tests | Status |
|---|---|---|---|---|
| FR-15 | Source and as-of date required; Whyte validated; candidate vs verified; correction supersedes; sensitive facts Curator/Engineer/Admin only; lost flag; related drawings by class; Ask answers from verified facts only | `locomotives.py`, `/locomotives*`, `/loco-facts/*`, Locomotives tab, `cli loco-seed`, `ask._ask_locomotive` | `tests/test_locomotives.py` (58 tests) | Implemented and tested; 17/17 locomotive and ship cases in `evaluate_ask.py` (author-written, not blind). **Facts were read from public web pages by the assistant and are unreviewed candidates until a curator checks them against the sources.** |

Reuses K3 (curator verification), K4 (verified-only), K5 (no approval claims) and NFR-04. Contributions: any role may add a locomotive or fact; limits are 300 characters and 30 waiting items per person; `GET /loco-facts/queue` is for Curator, Engineer and Admin. Not done: identity beyond the header stand-in (so a contributor name can be faked), spam or abuse detection beyond the per-person limit, a real source check by a person, automatic re-checking of stale as-of dates, images of locomotives.

## Controls to requirements

K1 → NFR-07, NFR-06 · K2 → FR-03, NFR-05 · K3 → FR-09, NFR-03 · K4 → FR-11, FR-12, NFR-03 · K5 → FR-10, NFR-04. Component and control locations are in `ARCHITECTURE.md`.
