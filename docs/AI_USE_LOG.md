# AI use log

The Final Project requires a record of material AI assistance, rejected or revised output, and limitations, with human authority kept. This is a **draft** written from the build session. **Diego: read it, correct anything that is not how it went, and fill every `TODO(author)`.** It is your record, not the assistant's.

## 1. Tools

| Tool | Used for |
|---|---|
| Claude (Claude Code session, model `claude-sonnet-5-5` configured; the serving model may have differed) | Wrote most of the code, tests, synthetic-data generator, evaluation scripts, and the first drafts of the docs in this repository |
| Tesseract OCR | The default extractor in the running prototype (a tool, not an assistant) |

TODO(author): list any other AI tools you used for Assignment 2 or the report.

## 2. What the AI did, and what I decided

| Area | AI contribution | Human decision / check |
|---|---|---|
| Direction | None | I decided to build the Final Project on my Assignment 2 design rather than continue Assignment 2 or start a new idea. TODO(author): confirm. |
| Design | Implemented the Assignment 2 components and controls as code | The design (components, controls, authority boundary) is from my Assignment 2 report. TODO(author): say how much of that report was your own work and how much was AI-assisted. |
| Code and tests | Wrote the modules, 161 tests, scripts, the Ask agent and its evaluation harness | TODO(author): which parts you read line by line, ran yourself, and changed |
| Synthetic data and evaluation | Wrote the generator and evaluation | I know the numbers are optimistic and say so in the docs. TODO(author) |
| Documentation | Drafted README, architecture, traceability, validation, this log | TODO(author): rewrite in your own words where you want to, and check each claim against the code |

## 3. Output that was wrong, rejected or revised

These came from running the system, not from reading it, and are good to cite in the report.

| What the AI produced | Problem | Resolution |
|---|---|---|
| First synthetic sheets saved as colour PNGs | About 508 MB for the set | Switched to grayscale (170 MB) and generated on demand, not committed |
| First OCR line grouping | Merged left-column text with title-block text, so revision recall was 26% and scale 68% | Split lines at wide column gaps: revision 98%, scale 100% |
| First generator | Body shapes overlapped the title block and truncated drawing numbers (64%) | Confined shapes: 96% |
| Some of its own first tests | Asserted things the code did not promise (random cross-references, finding-aid wording) | Tests rewritten to state the real contract |
| Package and conflict logic | Demo showed three defects (late conflict ignored on approved fields; package silently chose between same-number sheets; no way to reject an item) | Fixed, with regression tests, and listed as deviations in `ARCHITECTURE.md` |
| First Ask evaluation run | Scored 54/58: gaps question returned nothing, an unknown class was silently dropped, extra keywords were ignored in listings | Fixed, regression tests added; a fourth phrasing of the unknown-class bug found later by hand and fixed |
| Ask guardrail | The approval-claim check matched the system's own disclaimer, so every answer was refused | Disclaimer reworded; lesson: test a rule against the system's own output |
| Alternative for the AI feature | A model- and embedding-based retrieval pipeline | Set aside: no network or key here, not reproducible, over-built; model kept as an optional hook behind the self-check |
| Seed locomotive facts | First attempt fetched Wikipedia pages directly and every fetch was refused; later fetches gave several facts that disagree between sources (T1 scrapping dates; Flying Scotsman location listing looked stale) | Search first, fetch only returned links; conflicting facts kept as notes or left unreviewed; all seed facts enter as candidates for a curator |
| Assignment 2 said FastAPI | The build uses Flask | Kept Flask and documented the change |
| Accuracy on synthetic data | Easy to read as a result about real drawings | Labelled in every place the numbers appear; not claimed as evidence |

TODO(author): add any suggestions you rejected during your own review that this draft does not know about.

## 4. Limitations of the AI and of this use of it

- The assistant ran the evaluation on data it also generated; good numbers there are expected and prove little.
- It cannot run the human studies, and none were run for this log. See `VALIDATION.md` section 4.
- It cannot confirm a provider's data terms, and the optional `llm` extractor has never been run.
- It wrote documentation fluently; fluent is not the same as verified. Each claim in `TRACEABILITY.md` should be spot-checked against the code and tests.

## 5. Human authority in the product

The same principle is built into the software: AI output is a candidate with a region and confidence; people verify; only the Engineer role sets engineering status; an AI-written finding aid must pass a deterministic citation check. These are enforced by tests listed in `TRACEABILITY.md`.

## 6. Privacy

No personal data, donor details, keys, or rights-restricted scans were put into the AI session or committed to the repository. TODO(author): confirm for Assignment 2 materials and for anything from the interview.
