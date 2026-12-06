# Usability session: review workbench (FR-09, NFR-11)

Target from Assignment 2: a curator can verify a typical title block in 90 seconds or less; every decision is attributable.

## Setup

- Run `make demo` once so sample data exists, or ingest 6 synthetic sheets with `--extract`; serve with `make serve`.
- Three volunteers who are not you. Give no training beyond one sentence: "Check each value against the crop and accept, correct, reject, or mark needs-info."
- Task per participant: verify the 11 title-block fields on 3 sheets. One sheet should contain a wrong value.
- Time each sheet from first field to the item showing VERIFIED. Note any help you gave.

## Results (fill in)

| Participant | Experience with archives | Sheet 1 (s) | Sheet 2 (s) | Sheet 3 (s) | Caught the wrong value? | Needed help? |
|---|---|---|---|---|---|---|
| P1 | | | | | | |
| P2 | | | | | | |
| P3 | | | | | | |

Median per sheet: ____ s (target ≤ 90). Met: yes / no.

## Observations

- Where did they hesitate or misread?
- Did anyone confuse "verified" with "approved for engineering use"?
- Was the crop big enough? Was text readable?
- Audit check: for each decision, does `GET /audit` show actor, time and reason?

## Changes made as a result
