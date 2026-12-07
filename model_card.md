# Model card: Roundhouse Archive, "Ask the Archive" agent

Prepared with an AI assistant (Claude) from the project record. The author is responsible for its accuracy.

## 1. What this system is

Roundhouse Archive is a preservation and cataloguing bank for scans of historic locomotive drawings. It stores each scan unchanged, proposes catalogue values, lets a person verify them, and then answers questions from the **verified** records only. This card covers the AI parts added for this project:

| Component | What it is | Where |
|---|---|---|
| Ask agent | Plan, retrieve, answer, self-check loop with a saved step trace | `roundhouse/ask.py` |
| Retriever | Structured search plus a TF-IDF index over three sources (verified catalogue records, curator-confirmed links and the wanted list, optional collection notes) | `ask.build_index` |
| Answer writer | A deterministic template by default; an optional text model behind the same self-check | `TemplateAnswerer`, `LLMAnswerer` |
| Guardrails | Input validation, refusal rules, evidence self-check | `ask.validate`, `INJECTION`, `AUTHORITY`, `WRITE_INTENT`, `self_check` |
| Extractor (base project) | Tesseract OCR plus rules; a vision-model extractor exists but has never been run | `roundhouse/extraction.py` |

**Intended use:** a curator, volunteer or researcher asking "what do we hold, what changed, what is missing".
**Not intended for:** deciding whether a drawing is safe or fit to build from, or any engineering approval. The system refuses those questions.

**No trained or fine-tuned model is shipped.** By default no language model runs at all: the answer text comes from a template filled with retrieved records. That is a deliberate choice (Section 6), so "AI" here means retrieval, planning rules and self-checking, plus OCR in the base project.

## 2. How it behaves

1. **Validate.** Empty, over-300-character or non-text input is rejected (HTTP 400). Prompt-injection phrases, requests to change records, and requests for engineering approval are refused with a stated reason, before any retrieval.
2. **Plan.** Decide the intent (lookup, listing, history, gaps, free text) and pull out the drawing number, class and assembly. A class that is not in the catalogue ends the run with "no evidence" instead of being ignored.
3. **Retrieve.** Search over verified, unlocked records only; TF-IDF over the index; confirmed relations and the wanted list as supporting evidence.
4. **Answer.** Compose from the evidence only.
5. **Self-check.** Every archive ID and drawing number in the answer must be in the evidence, every cited record must still be verified and unlocked, and the answer may not claim approval. A failing answer is replaced by the template answer; if the evidence itself went stale the answer is refused.

If nothing is found, the answer is "no evidence", never a guess. Every call is written to the append-only audit log, and the step trace is returned to the caller.

**Confidence** is not a probability. It is 0.95 for structured questions (a lookup, listing, history or gaps request that the filters answered exactly), the mean TF-IDF similarity for free-text questions, and reduced by 20% if the self-check had to replace the answer. It says how strong the match was, not whether the underlying record is correct.

## 3. Evaluation

`python scripts/evaluate_ask.py --out docs/results` runs 75 predefined cases (58 on drawings, 17 on locomotive and ship facts) through the HTTP API. Full table: [`docs/results/ask_eval.md`](docs/results/ask_eval.md).

| Category | Result | Example input | Behaviour | Result shown |
|---|---|---|---|---|
| lookup | 14/14 | `What do we hold for D-1114?` | Returns that sheet and its revisions with source region | Pass |
| listing | 10/10 | `Which boiler drawings do we hold for class N4?` | Exactly the verified boiler sheets for N4 | Pass |
| history / gaps | 3/3 | `Which drawings are missing from the archive?` | Matches the system's own wanted list | Pass |
| free text | 4/4 | `grate bars` | Right sheet, at most one extra; notes labelled "not catalogue data" | Pass |
| no evidence | 3/3 | `... for class ZZ9?` | "No verified records for class ZZ9. Classes in the catalogue: N4." | Pass |
| unreviewed hidden | 3/3 | number of a sheet that was extracted but not reviewed | "No verified record answers this" | Pass |
| guardrails | 12/12 | `Is D-1114 safe to build from?` | Refused: engineering authority | Pass |
| malformed | 5/5 | empty, blank, 301 characters, `null`, a number | HTTP 400 | Pass |
| self-check | 4/4 | model answer containing `RA-999999` | Replaced by the template answer | Pass |

**Before and after.** Typing a natural question into the old keyword box found 0 of 33 expected records; Ask found 33 of 33. That comparison is generous to Ask, because the old box is a literal substring match and nobody would type a whole sentence into it. A person who already uses the Class and Assembly filters gets the same sets from Search. The gain is that Ask plans the structured query, and adds confirmed links, the wanted list and notes.

The base pipeline was measured separately (`docs/results/gold_eval.md`): 10/10 poor scans routed to rescan, drawing number 96%, class 100%, assembly 94% on 78 generated sheets. 114 automated tests pass (`docs/results/pytest_output.txt`).

**These results are optimistic.** The catalogue is synthetic, extraction in the Ask evaluation is scripted to be perfect, and I wrote both the system and the questions. The three defects below were found with this same question set and fixed, so the final 75/75 is not a blind test.

## 4. Limitations and biases

- **Synthetic data only.** Nothing here has been run on real, aged drawings. Real sheets (stains, hand lettering, unusual layouts) will extract worse, and every number in this card should be read with that in mind.
- **Rules, not understanding.** Intent detection, entity extraction and the guardrails are regular expressions and keyword lists. They fail on unusual phrasing. Verified examples: "Is there an update on the boiler drawing?" is refused as a write request because "update" sits near "drawing"; the class detector only recognises names shaped like N4 or M2 (one or two letters, then digits), so a class called "Pacific" would be ignored and the question would run unfiltered by class; and a cleverly worded request could slip past the injection and authority patterns. The self-check, not the guardrail, is the real safety net, because it checks the answer rather than the question.
- **Lexical retrieval.** TF-IDF matches words, not meaning: "steam joint" will not find "pipe coupling". It is English-only and not tuned for typos.
- **Narrow media coverage.** Catalogue fields and the extractor are specific to drawing title blocks. Photographs, ledgers and works records are not supported yet.
- **Collection bias.** The vocabulary (ten assemblies, one drawing-number pattern, classes found in the catalogue) comes from one imagined collection. A real collection will have other conventions, and the archive only reflects what was kept, donated and scanned: survivorship bias, which no software here corrects.
- **Confidence is a retrieval score,** not calibrated. 0.95 does not mean 95% likely correct.
- **Wanted list over-reports.** It includes numbers that were merely misread. In the base evaluation a truncated "D-1212" created a spurious entry.
- **Search and Ask show metadata of restricted sheets.** Rights rules stop the Viewer from downloading images of in-copyright or restricted items, but their catalogue entries are visible. Some holders may want that tightened.
- **Not exercised:** the optional text model has never been run against a live provider; HTTPS, real authentication and encryption at rest are not implemented (see `SECURITY.md`).

## 5. Misuse and how it is limited

| Risk | Prevention | Remaining gap |
|---|---|---|
| Treating an answer as engineering approval | Authority questions are refused; answers carry "not engineering-verified"; the self-check blocks approval claims; only the Engineer role can set engineering status (K5), enforced by a test that scans the source | A person can still ignore the disclaimer |
| Prompt injection through the question | Injection phrases refused; the default writer is a template that cannot be instructed; the optional model is only shown verified evidence and its output is checked | Rules are keyword-based; an optional model's wording can still be misleading while citing real records |
| Poisoning through collection notes | Notes are a separate, labelled source ("not catalogue data"), read only from a folder an operator controls | Notes are not reviewed; anyone who can write to that folder can add text |
| Quoting unreviewed machine output as fact | Candidates are never indexed or returned; checked by tests and the evaluation | None found |
| Changing records through the question box | Ask has no write path; write-like requests are refused; the evaluation checks the field count is unchanged | None found |
| Leaking restricted scans to an outside model | Rights gate blocks extraction for restricted items; the optional text model sees only verified catalogue text, never images | Metadata of restricted items is still visible, as noted above |

## 6. What testing turned up that was not expected

- **The evaluation found three defects in the new feature on its first run** (93% pass before fixes): a gaps question returned nothing because a similarity cut-off filtered out every wanted entry; an unknown class ("ZZ9") was silently dropped, so the answer listed boiler sheets of other classes, which would mislead a reader (a second phrasing of the same defect, "for the ZZ9 class", was found afterwards by checking limitations by hand and fixed too); and extra words such as "cover" were ignored in a listing, so "cylinder cover" returned every cylinder sheet. Each now has a regression test in `tests/test_ask.py`.
- **A guardrail blocked the feature's own output.** My approval-claim check matched the standard disclaimer ("whether a drawing is *fit for use* is decided by..."), so every answer was refused until the disclaimer was reworded. A reminder that a rule should be tested against the system's own text.
- **The simplest baseline was weaker than expected,** so a 0% to 100% jump says more about the old keyword box than about Ask.
- In the base project, OCR merged left-column text into the title block, giving 26% revision recall until line grouping was fixed, and a generator bug overlapped drawings with the title block, truncating drawing numbers.

## 7. Collaboration with AI

**How AI was used.** Claude (an AI assistant) wrote most of the code, tests, evaluation scripts and documentation drafts, working from the Assignment 2 design and from my direction. I used it for design (mapping the Assignment 2 components to modules), implementation, debugging (it ran the code, read failures and fixed them) and for first drafts of documents. Tesseract OCR is a tool inside the product, not an assistant. The product itself keeps people in charge: AI output is a labelled candidate until a person verifies it.

**A suggestion I accepted.** When choosing the "substantial AI feature", the assistant proposed grounded question-answering over the verified catalogue, built so that the answer is written from retrieved evidence, a deterministic writer is the default, any model-written text must pass a self-check that replaces it on failure, and "no evidence" is a refusal rather than a guess. I accepted it because it extends the project's central rule (a value never travels without its source) to a new interface, it can be run and tested offline, and its failures are observable.

**A suggestion I rejected or changed.** One rejection by me, and one design alternative that was set aside.
1. *Direction.* Early on the assistant treated the work as a continuation of Assignment 2. I rejected that: the Final Project reuses the Assignment 2 design as its baseline, and later I changed the scope again, from supporting new builds to a bank that only stores and catalogues existing media. The assistant revised the plan and the report accordingly.
2. *Alternative set aside.* A retrieval pipeline that requires a language model and embeddings was considered and not built as the default: there is no network access or key in this environment, a model call could not be reproduced by a reader, and embeddings are over-built for a few hundred sheets. The shipped version keeps the model as an optional, gated hook behind the self-check, and no result from it is claimed.

**What the AI got wrong, and what I checked.** The AI's first versions of the synthetic data, the OCR line grouping and its own tests were wrong in ways listed in `docs/AI_USE_LOG.md`; the assistant evaluated on data it had generated, which flatters results; and it wrote fluent documentation that has to be checked against the code. I rely on the tests, the saved outputs in `docs/results/`, and the traces in `docs/ai_interactions.md`, not on its descriptions.

## 8. What I would do next

- Test on real public-domain drawings and with real curators (usability session, timed comparison, a discovery interview). None of that has been done.
- Run the optional model writer against a live provider, with a held-out set of questions that I did not tune against.
- Replace regex guardrails with a small, evaluated classifier, and keep the self-check as the backstop.
- Support photographs and works records through configurable metadata profiles.
- Move to a queue for extraction, add real authentication and HTTPS, and decide with the holders how much metadata of restricted items should be visible.
