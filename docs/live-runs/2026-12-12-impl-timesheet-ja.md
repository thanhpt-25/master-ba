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

## Result of the first live run (2026-12-12, owner's machine, copy of PRJ-001 "HRM")

`timesheet_ja.md` (PRJ-002) did not reach the implementation: Basic Design needed one resume, and Detail Design failed three times (a gateway 502 on malformed tool-call arguments; sonnet 5.5 returned empty `items` three times; opus 5.5 with 64k output gave no answer in 37 minutes). The run was done on a copy of the finished HRM chain instead (PRJ-001, 17 slices, stack `nestjs-react`, strong opus 5.5, standard sonnet 5.5, light haiku 4.5 except where noted). It stopped at 11 of 17 slices. The owner's real project was not touched.

| Item | Value |
|---|---|
| Stack | nestjs-react |
| Status | escalated at SL-12, 11/17 slices done |
| Tokens | 2.72 million for RUN-0025 (test writer 769k, coder 292k, reviewer 99k, architect 11k); the DR part alone about 2.55 million (haiku 1.56 million, sonnet 389k, opus 209k) |
| Wall-clock | about 2 hours before the DR, 64 minutes for the DR part |
| UT | 67/67 pass; IT and ST not run (they run after the last slice) |
| Coverage | domain 96.6%, application 99.2% (target 80%); infrastructure 37%, interface 27% (not counted); frontend 100% |
| Escalations | 11: lint or type errors in test files (4), the stopped slice's half-written code kept on resume (1), missing role codes in the design (4), gateway or no-progress (2) |
| DR run | DR-0129 added role codes (HR_STAFF, DEPT_HEAD, EMPLOYEE, SYSTEM_ADMIN) to the Detail Design: propagated in 2 min 21 s (Detail Design v6, UT spec v5). `--resume-from-dr` kept 5 slices, re-ran SL-04, then built SL-07 to SL-11 |

What the run showed, and what was fixed (PRs 44.8 to 44.12):

1. The test writer answered a coder question with words and no files; `files` arrived as JSON text; `any` in tests failed lint (#74).
2. A resumed slice kept its half-written code, so new tests passed at once and the red step was never valid (#75).
3. Unused variables in tests failed lint, and the coder had added an `eslint.config.js` that ESLint reads before the protected `.mjs`; configs are now protected and refreshed on resume (#76).
4. A run that escalated for a gap in the design could not use the DR that filled it, and the token counter dropped after a resume (#77).
5. The light-tier test writer wrote tests that call APIs the code does not have (about 61% of the DR run's tokens; 6 of 11 slices moved it to the strong tier). The test writer is now a standard-tier role, and a type or lint failure that lies only in test files goes back to it (spec 44 section 10.4).

The design gap that blocked SL-07 (no role codes in the Detail Design) is a finding about the documents, not about the harness: a DR fixed it. Still to measure: the system step (IT and ST) and a DR run on a run that finished.

