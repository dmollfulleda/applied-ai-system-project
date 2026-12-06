# Security and privacy

## Please do not publish
Donor contact details, scans you do not have rights to share, API keys, or the `var/` data folder.
`.gitignore` covers `var/`, `.env`, and databases, but it cannot protect you from adding the wrong file by hand.

## What the prototype does and does not protect

| Control | State |
|---|---|
| Role-based access, engineer-only engineering status, rights gate before any external model call | Implemented and tested |
| Model receives only the access derivative, never the master | Implemented and tested |
| External extractor refuses to run until the operator confirms the provider's no-training / no-retention terms | Implemented (env flag), not tested against a live provider |
| Ask agent: read-only, audited, role-checked; refuses injection, write and approval requests; self-check blocks answers that cite anything outside verified evidence; quotes no locked record | Implemented and tested (keyword-based guardrails, see `model_card.md`) |
| Authentication | **Not implemented.** Identity is read from `X-User` / `X-Role` headers so the permission model can be tested. Put real authentication in front of this before any real deployment. |
| HTTPS and encryption at rest | **Not implemented in code.** Deploy behind a TLS-terminating proxy and an encrypted volume. |
| Off-site backup | `python -m roundhouse backup` makes a consistent copy; moving it off-site is up to the operator. |
| Donor contact data kept separately from the catalogue | **Not implemented.** The prototype stores no donor personal data; do not put any in the free-text fields. |

## Reporting a vulnerability
Email the maintainer (address on the GitHub profile). Please do not open a public issue for a vulnerability.
