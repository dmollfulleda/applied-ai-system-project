# Contributing

This is a course prototype that I intend to keep maintaining, so changes are welcome if they keep its rules intact.

## Ground rules

These come from the design and are enforced by tests. A change that weakens one needs a written reason in the pull request.

1. **A value never travels without its source.** Every catalogue field keeps its image region; a field without a region cannot be verified.
2. **Candidate and verified stay separate.** Search and packages read verified records only.
3. **Only the Engineer role sets engineering status.** `roundhouse/escalation.py` is the only place that writes it (`tests/test_authority.py` checks this by scanning the source).
4. **Masters are write-once.** Nothing opens a master for writing.
5. **Restricted sheets never reach an external model** (rights gate, K1).
6. **AI output is a candidate.** If a model writes text that ends up in a package, the citation check must still pass.

## Workflow

```bash
python3 -m venv .venv && source .venv/bin/activate
make install
make test        # about 45 s; the OCR test is skipped if tesseract is missing
```

- Add or change a test with every behaviour change. Name the requirement in the test module docstring or a comment (FR-xx / NFR-xx).
- If you change extraction or the rules, run `make eval` and commit the updated `docs/results/` if numbers move.
- Keep commits small and the message about *why*. Do not commit anything under `var/`, any `.env`, scans you do not have rights to publish, or donor details.
- Using an AI assistant is fine. Review every line it writes and note material assistance in `docs/AI_USE_LOG.md`.

## Reporting a problem

Open an issue with the Archive ID (not the scan, if it is restricted), what you expected, and what happened. For security issues see `SECURITY.md`.
