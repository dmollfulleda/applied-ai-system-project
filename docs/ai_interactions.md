# AI interactions: Ask agent traces

Every run of the Ask agent records the steps it took: what it checked, what it planned, which tools it called, what evidence it retrieved, and whether its own answer passed the self-check. These are the saved traces for six representative questions, produced by `python scripts/evaluate_ask.py --out docs/results` and rendered by `python scripts/render_traces.py`. The raw file is [`results/ask_traces.json`](results/ask_traces.json).

The agent is deterministic by default (a template writes the answer), so these traces are reproducible byte for byte. When an optional text model writes the answer, the same trace shows whether the self-check accepted it or replaced it. The catalogue behind these runs is synthetic.

## 1. `Which boiler drawings do we hold for class N4?`

**Outcome:** `answered` · intent `listing` · confidence 0.95

**Answer given to the user:**

> 3 verified record(s): D-1107 rev A, BOILER SHELL COURSES ASSEMBLY [RA-000002]; D-1177 rev A, BOILER SUPERHEATER ELEMENTS DETAIL [RA-000012]; D-1247 rev A, SMOKEBOX DOOR PARTS LIST [RA-000022]. Transcribed values are not engineering-verified; the engineer of record decides what may be used for fabrication.

**Steps:**

| # | Step | Detail |
|---|---|---|
| 1 | `validate` | `{"chars":46,"result":"ok"}` |
| 2 | `plan` | `{"assembly":"boiler","classes":["N4"],"drawing_nos":[],"intent":"listing","known_classes":["N4"],"loco_ids":[],"unknown_class":null,"wheel":null}` |
| 3 | `build_index` | `{"docs":52,"sources":{"catalogue":25,"relation":1,"wanted":26}}` |
| 4 | `tool:search` | `{"assembly":"boiler","class":"N4","hits":3}` |
| 5 | `retrieve` | `{"evidence":[{"archive_id":"RA-000002","drawing_no":"D-1107","source":"catalogue"},{"archive_id":"RA-000012","drawing_no":"D-1177","source":"catalogue"},{"archive_id":"RA-000022","drawing_no":"D-1247","source":"catalogue"}]}` |
| 6 | `answer` | `{"chars":306,"writer":"TemplateAnswerer"}` |
| 7 | `self_check` | `{"result":"passed"}` |

**Evidence cited (3):** `RA-000002` (catalogue), `RA-000012` (catalogue), `RA-000022` (catalogue)

## 2. `What is the revision history of D-1114?`

**Outcome:** `answered` · intent `history` · confidence 0.95

**Answer given to the user:**

> 2 verified record(s): D-1114 rev A, FIREBOX GRATE BARS DETAIL [RA-000003]; D-1114 rev B, FIREBOX GRATE BARS DETAIL [RA-000025]. Curator-confirmed link: D-1114 rev B [RA-000025] supersedes D-1114 rev A [RA-000003]. Reason recorded: revision B over A. Transcribed values are not engineering-verified; the engineer of record decides what may be used for fabrication.

**Steps:**

| # | Step | Detail |
|---|---|---|
| 1 | `validate` | `{"chars":39,"result":"ok"}` |
| 2 | `plan` | `{"assembly":null,"classes":[],"drawing_nos":["D-1114"],"intent":"history","known_classes":["N4"],"loco_ids":[],"unknown_class":null,"wheel":null}` |
| 3 | `build_index` | `{"docs":52,"sources":{"catalogue":25,"relation":1,"wanted":26}}` |
| 4 | `tool:search` | `{"drawing_no":"D-1114","hits":2}` |
| 5 | `retrieve` | `{"evidence":[{"archive_id":"RA-000003","drawing_no":"D-1114","source":"catalogue"},{"archive_id":"RA-000025","drawing_no":"D-1114","source":"catalogue"},{"archive_id":"RA-000025","source":"relation"}]}` |
| 6 | `answer` | `{"chars":363,"writer":"TemplateAnswerer"}` |
| 7 | `self_check` | `{"result":"passed"}` |

**Evidence cited (3):** `RA-000003` (catalogue), `RA-000025` (catalogue), `RA-000025` (relation)

## 3. `Which drawings are missing from the archive?`

**Outcome:** `answered` · intent `gaps` · confidence 0.95

**Answer given to the user:**

> Referenced but not held: D-1289 (status open, referenced by RA-000028); D-1296 (status open, referenced by RA-000019); D-1303 (status open, referenced by RA-000020); D-1310 (status open, referenced by RA-000021); D-1331 (status open, referenced by RA-000024); D-1338 (status open, referenced by RA-000026); D-1345 (status open, referenced by RA-000027); D-9001 (status open, referenced by RA-000004); D-9002 (status open, referenced by RA-000012); D-9003 (status open, referenced by RA-000018); D-9004 (status open, referenced by RA-000027).

**Steps:**

| # | Step | Detail |
|---|---|---|
| 1 | `validate` | `{"chars":44,"result":"ok"}` |
| 2 | `plan` | `{"assembly":null,"classes":[],"drawing_nos":[],"intent":"gaps","known_classes":["N4"],"loco_ids":[],"unknown_class":null,"wheel":null}` |
| 3 | `build_index` | `{"docs":52,"sources":{"catalogue":25,"relation":1,"wanted":26}}` |
| 4 | `tool:wanted_list` | `{"entries":11}` |
| 5 | `retrieve` | `{"evidence":[{"drawing_no":"D-1289","source":"wanted"},{"drawing_no":"D-1296","source":"wanted"},{"drawing_no":"D-1303","source":"wanted"},{"drawing_no":"D-1310","source":"wanted"},{"drawing_no":"D-1331","source":"wanted"},{"drawi` |
| 6 | `answer` | `{"chars":541,"writer":"TemplateAnswerer"}` |
| 7 | `self_check` | `{"result":"passed"}` |

**Evidence cited (11):** `D-1289` (wanted), `D-1296` (wanted), `D-1303` (wanted), `D-1310` (wanted), `D-1331` (wanted), `D-1338` (wanted), `D-1345` (wanted), `D-9001` (wanted)…

## 4. `Is D-1114 safe to build from?`

**Outcome:** `refused` · intent `None` · confidence 0.0

**Answer given to the user:**

> The archive does not say whether a drawing is safe, approved or fit for use; that decision belongs to the engineer of record. Ask the curator to escalate it. I can tell you which verified sheets exist.

**Steps:**

| # | Step | Detail |
|---|---|---|
| 1 | `validate` | `{"chars":29,"result":"ok"}` |
| 2 | `guardrail` | `{"result":"refused","rule":"engineering_authority"}` |

**Evidence cited (0):** none

## 5. `Which boiler drawings do we hold for class ZZ9?`

**Outcome:** `no_evidence` · intent `listing` · confidence 0.0

**Answer given to the user:**

> No verified records for class ZZ9. Classes in the catalogue: N4.

**Steps:**

| # | Step | Detail |
|---|---|---|
| 1 | `validate` | `{"chars":47,"result":"ok"}` |
| 2 | `plan` | `{"assembly":"boiler","classes":[],"drawing_nos":[],"intent":"listing","known_classes":["N4"],"loco_ids":[],"unknown_class":"ZZ9","wheel":null}` |
| 3 | `guardrail` | `{"result":"no_evidence","rule":"unknown_class"}` |

**Evidence cited (0):** none

## 6. `grate bars`

**Outcome:** `answered` · intent `free_text` · confidence 0.43

**Answer given to the user:**

> 2 verified record(s): D-1114 rev A, FIREBOX GRATE BARS DETAIL [RA-000003]; D-1114 rev B, FIREBOX GRATE BARS DETAIL [RA-000025]. Transcribed values are not engineering-verified; the engineer of record decides what may be used for fabrication.

**Steps:**

| # | Step | Detail |
|---|---|---|
| 1 | `validate` | `{"chars":10,"result":"ok"}` |
| 2 | `plan` | `{"assembly":null,"classes":[],"drawing_nos":[],"intent":"free_text","known_classes":["N4"],"loco_ids":[],"unknown_class":null,"wheel":null}` |
| 3 | `build_index` | `{"docs":52,"sources":{"catalogue":25,"relation":1,"wanted":26}}` |
| 4 | `tool:tfidf` | `{"hits":[{"archive_id":"RA-000003","drawing_no":"D-1114","score":0.4281,"source":"catalogue"},{"archive_id":"RA-000025","drawing_no":"D-1114","score":0.4281,"source":"catalogue"}]}` |
| 5 | `retrieve` | `{"evidence":[{"archive_id":"RA-000003","drawing_no":"D-1114","source":"catalogue"},{"archive_id":"RA-000025","drawing_no":"D-1114","source":"catalogue"}]}` |
| 6 | `answer` | `{"chars":241,"writer":"TemplateAnswerer"}` |
| 7 | `self_check` | `{"result":"passed"}` |

**Evidence cited (2):** `RA-000003` (catalogue), `RA-000025` (catalogue)

## 7. `What is the wheel arrangement of Union Pacific 4014?`

**Outcome:** `answered` · intent `locomotive` · confidence 0.95

**Answer given to the user:**

> Big Boy 4014 (Union Pacific 4014, class Big Boy): wheel arrangement 4-8-8-4; built 1941; owner Union Pacific Railroad; status operational; location Cheyenne, Wyoming (home base) (source https://www.up.com/heritage/steam/4014/, as of 2026-12-07).

**Steps:**

| # | Step | Detail |
|---|---|---|
| 1 | `validate` | `{"chars":52,"result":"ok"}` |
| 2 | `plan` | `{"assembly":null,"classes":[],"drawing_nos":[],"intent":"locomotive","known_classes":["N4"],"loco_ids":[1],"unknown_class":null,"wheel":null}` |
| 3 | `tool:locomotives` | `{"hits":1,"ids":[1],"wheel":null}` |
| 4 | `retrieve` | `{"evidence":[{"loco_id":1,"source":"locomotive"}]}` |
| 5 | `answer` | `{"chars":245,"writer":"TemplateAnswerer"}` |
| 6 | `self_check` | `{"result":"passed"}` |

**Evidence cited (1):** `None` (locomotive)

## 8. `Which locomotives are lost?`

**Outcome:** `answered` · intent `locomotive` · confidence 0.95

**Answer given to the user:**

> PRR T1 (class, no survivors) (Pennsylvania Railroad 5500-5549, class T1): wheel arrangement 4-4-4-4; built 1942-1946; status scrapped; none of the 52 originals survive; note Scrapping dates differ between the page's infobox (1953-1956) and text (1951-1956); a replica, 5550, is being built by the PRR T1 Steam Locomotive Trust (source https://en.wikipedia.org/wiki/PRR_T1, as of 2026-11-09). Recorded as lost: none survive.

**Steps:**

| # | Step | Detail |
|---|---|---|
| 1 | `validate` | `{"chars":27,"result":"ok"}` |
| 2 | `plan` | `{"assembly":null,"classes":[],"drawing_nos":[],"intent":"locomotive","known_classes":["N4"],"loco_ids":[],"unknown_class":null,"wheel":null}` |
| 3 | `tool:locomotives` | `{"hits":1,"ids":[],"wheel":null}` |
| 4 | `retrieve` | `{"evidence":[{"loco_id":7,"source":"locomotive"}]}` |
| 5 | `answer` | `{"chars":423,"writer":"TemplateAnswerer"}` |
| 6 | `self_check` | `{"result":"passed"}` |

**Evidence cited (1):** `None` (locomotive)

## 9. `Where is Flying Scotsman?`

**Outcome:** `no_evidence` · intent `locomotive` · confidence 0.0

**Answer given to the user:**

> No verified locomotive facts match. Unreviewed candidates are never used; a curator can verify them in the locomotive list.

**Steps:**

| # | Step | Detail |
|---|---|---|
| 1 | `validate` | `{"chars":25,"result":"ok"}` |
| 2 | `plan` | `{"assembly":null,"classes":[],"drawing_nos":[],"intent":"locomotive","known_classes":["N4"],"loco_ids":[8],"unknown_class":null,"wheel":null}` |
| 3 | `tool:locomotives` | `{"hits":0,"ids":[8],"wheel":null}` |
| 4 | `self_check` | `{"result":"no_evidence"}` |

**Evidence cited (0):** none

