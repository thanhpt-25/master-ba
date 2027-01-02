# Spec 68: a ledger of what the agents were stopped for, across runs and projects

Status: v0.1 (2027-01-02). Second step of the plan for a memory of lessons (the feasibility review of 2027-01-02). Builds on spec 11 section 2.2 (QA issues by checklist id, `scripts/qa_issue_stats.py`), spec 44 (the implementation run and its report) and spec 67 (fix notes of a slice). No model is called. Direction of the owner: true root cause first, a small targeted change, nothing that works today may regress.

## 1. What was found

What the agents keep getting wrong is learned today by hand: `stacks/*/conventions.md` got 16 commits in two weeks, most of them rules taken from live runs by reading their logs. Every run already records its failures with stable keys (the QA checklist id of an issue, the text of a gate message, the key of a fix note of spec 67), but only per run: `scripts/qa_issue_stats.py` counts one project, and nothing counts across projects which key fails in the **first round**, which is where a standing lesson would have helped.

## 2. The ledger

`masterba lessons ledger` reads every project of the work tree and writes `lessons/ledger.jsonl` under the work tree root, one line per **row**, rebuilt from the runs each time (it is derived data: deleting it loses nothing). A row is one key in one run:

| Field | Meaning |
|---|---|
| `project`, `run_id`, `stage` | where (`stage` as in `team-summary.json`: `BRD`, `SRS`, `BASIC_DESIGN`, `DETAIL_DESIGN`, `CODE`, ...) |
| `role` | the agent the failure went to (`writer`, `designer`, `tester`, `coder`, ...) |
| `source` | `qa` (a QA issue), `gate` (a draft gate message), `code-gate` or `review` (an implementation fix note) |
| `key` | `qa: SRS-07`; `gate: <the message, values replaced>`; the key of the fix note |
| `first_round` | the first round in which the key was raised (1 for an implementation fix note: the first coder attempt of a slice is its round) |
| `rounds` | in how many rounds of the run it was raised |
| `fixed` | the run ended `done`, or the key was not raised in the run's last round |
| `run_status` | the status of the run |
| `models` | the models of the run's calls, when its report names them (implementation runs, spec 56 totals by model); empty otherwise |

**Document stages** (`runs/RUN-*/mailbox.json` and `team-summary.json`):

- a QA issue is a message from `qa` whose body begins with `[ID] ` and is not a downgrade note (as spec 11 section 2.2 counts them); the key is `qa: ID`, the role is the recipient;
- a gate message is a message from `gate`; an answer that could not be used (`the last answer could not be used: ...`) is the model's, not the document's, and gives no row; the key is `gate: ` and the message with ids, numbers, dates and quoted values replaced (`impl/causes.normalised`), at most 120 characters.

**Implementation runs** (`code/reports/RUN-*.json`): the report's slices gain `fixed`, the keys of the fix notes of spec 67 the slice made (kept whatever `impl_carry_notes` says). Each gives a row with `source` from the key (`gate:` is `code-gate`, `review:` is `review`), role `coder`, `first_round` 1, `fixed` true (a slice is in the report's `fixed` only when it finished). `run_status` is `reported` (the report is written when a run finishes its slices).

No document text goes into the ledger. A key and a role are all that is kept; every key is passed through `guard.Masker.redact` (spec 30) before it is written, so a value a gate quoted and the normalising missed is masked.

## 3. The report

`masterba lessons report [--stage S] [--source X] [--top N]` reads the ledger (it builds it first when there is none, or with `--rebuild`) and prints JSON: per key, most runs first,

- `runs` and `projects`: in how many runs and projects it was raised;
- `first_round_runs`: in how many runs it was raised in round 1;
- `fixed_runs`: in how many runs it was fixed;
- `stages`, `roles`, `models`: where it came from;
- `candidate`: true when `first_round_runs` is at least `min_runs` (default 3) in at least `min_projects` (default 2) projects (`--min-runs`, `--min-projects`): the threshold at which spec 69 proposes a lesson.

And the totals: runs and projects read, rows, keys. With no run in the work tree the report is empty and the command exits with 3.

## 4. Limits

- A gate key is as good as the normalising: one cause may give two keys.
- The ledger does not know which prompt or checklist a run used; spec 69 keeps that for the lessons it proposes.
- Runs before spec 67 have no `fixed` in their report and give no implementation rows; their document stages give rows.
- Bench batches (spec 17) keep their own records; spec 70 reads them.

## 5. Tests

- `tests/lessons/test_ledger.py`: rows of a document stage (QA issue, downgrade note left out, gate message, unusable answer left out, first round, rounds, fixed with a done run and with the key gone from the last round), rows of an implementation report (`fixed`, models), masking of a key, the ledger file rebuilt, a broken file skipped.
- `tests/lessons/test_report.py`: counts per key, the candidate threshold, filters, top.
- `tests/test_cli_lessons.py`: `masterba lessons ledger` and `lessons report` on a work tree with runs, and exit 3 with none.
- `tests/pipeline/test_impl_carry.py`: the report's slice lists the keys it fixed.

## 6. Acceptance

- [x] Sections 2 and 3 built, with the tests of section 5.
- [x] The full suite, ruff, ruff format and mypy strict pass as on main; coverage stays above the floor (2236 passed, 97.02 %).
