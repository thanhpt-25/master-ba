# Live run of the Implementation phase on `timesheet_ja.md` (spec 44, PR 44.7)

Status on 2026-12-12: **not run yet.** This page records why and gives the exact procedure, so the run can be done once and measured like spec 38 section 6.

## Why it was not run from the build environment

- The cloud session that built PRs 44.1 to 44.7 has no model key (`ANTHROPIC_API_KEY` or an OmniRoute endpoint) and cannot reach the owner's gateway, so no agent can answer.
- Everything else was proven with fake models and the real Docker sandbox: `uv run pytest` (1574 tests), `uv run pytest -m sandbox tests/impl` (both stacks, IT against PostgreSQL, ST with Playwright), and the API and dashboard tests.

## Procedure (on the owner's machine, with Docker and the models configured)

1. Prepare the chain once: run the four document stages on `tests/fixtures/intake/timesheet_ja.md` (BRD, SRS, Basic Design, Detail Design) and approve the detail phase.
2. Check the sandbox: `masterba sandbox check`, then `masterba sandbox build nestjs-react` (set `MASTERBA_SANDBOX_CA_FILE` behind a proxy).
3. Tiers: `MASTERBA_MODEL` (coder), `MASTERBA_STRONG_MODEL` (architect, reviewer), `MASTERBA_LIGHT_MODEL` (test writer, e2e writer). Send a tiny forced-tool call to each model first (see the OmniRoute notes in memory).
4. Run: `masterba --root DIR run impl --project PRJ-001 --stack nestjs-react`. Exit code 3 means escalated; continue with `--resume RUN-####`.
5. Record, from `code/reports/RUN-####.json` and the run summary:
   - status, number of slices, escalations and their reasons;
   - tokens per role and per model, wall-clock time;
   - per slice: red and green attempts, review rounds, gate failures, roles moved to the strong tier;
   - test results per level (UT, IT, ST) and coverage of the domain and application layers against 80%.
6. Change run: write one DR that changes a number in a detail design item, propagate it, then `masterba run impl --project PRJ-001 --resume-from-dr DR-####`. Record which slices re-ran and the cost compared with the first run.

## Measurements

| Item | Value |
|---|---|
| Stack | |
| Models (strong / standard / light) | |
| Status | |
| Slices done / total | |
| Tokens (total, by role) | |
| Wall-clock | |
| UT / IT / ST passed | |
| Coverage domain / application | |
| Escalations | |
| DR run: slices re-run, tokens | |
