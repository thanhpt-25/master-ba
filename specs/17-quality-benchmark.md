# Spec 17: a benchmark that measures the documents

Status: v0.1 (2027-01-01). Phase 17 of [docs/next-steps.md](../docs/next-steps.md) (gaps A1, B3, B4), built on the owner's choice of 2027-01-01 after the comparison with an enterprise AI architecture ("đánh giá chất lượng tự động"). Builds on spec 19 part 2 (the quality report and its rubric), spec 53 (replay of a recorded run) and spec 56 (tokens by kind and model). Direction of the owner: measure before building; a baseline run with a real model spends money and waits for the owner's yes.

## 1. What was found

A prompt, a model or a harness change is judged today by one run and by eye. One full live run of the document stages exists (`timesheet_ja.md`, 2026-11-03, 421,345 tokens, spec 11 section 10.3), run before the review gates existed. Nothing tells whether a change makes the BRD, SRS, Basic Design and Detail Design better or worse, what a chain costs on another model, or how often a stage reaches `done`.

What exists already, but is not put together:

- `masterba quality` measures a project's documents without a model (items, upstream and downstream traced, missing sections, style findings, open questions) and prints an empty rubric (spec 19 part 2).
- `scripts/qa_issue_stats.py` counts QA rules over a project's run records.
- `docs/pilot/scoring-checklist.md` is the rubric a reviewer fills in by hand.
- `ReplayLLM` (spec 53) answers model calls from a run's transcripts, but only `masterba run impl` uses it, and a document stage's transcripts do not mark an answer that could not be read, so a replay of a document stage stops there.

**Cause.** There is no fixed set of intakes, no command that runs the chain on them unattended, and no record that keeps what each run measured next to what a person scored.

## 2. The benchmark set

`benchmarks/cases/<case>/case.json` and the intake it names. A case:

| Field | Meaning |
|---|---|
| `id` | the case's name, the folder's name (`timesheet-ja`) |
| `title` | one line for the report |
| `intake` | the intake file in the case's folder |
| `language` | `ja` or `en`, the project's document language |
| `stages` | the document stages to run, in order; default `brd`, `srs`, `basic`, `detail` |
| `config` | fields of `project.json` to set (round limits, token budget, ...), checked as `ProjectConfig` |

Four cases:

| Case | Intake | Why |
|---|---|---|
| `timesheet-ja` | `timesheet_ja.md` of `tests/fixtures/intake` (77 lines) | the one chain that ran live before; comparable |
| `hrm-employee-ja` | `hrm_employee_ja.txt` of `tests/fixtures/intake` | small Japanese intake, fast and cheap |
| `expense-en` | a new English intake, expense claims of a small company | the English path |
| `large-ja` | a Japanese intake of 300+ requirements, written by `scripts/make_large_intake.py` | scale (gap B2); a test fails when the file and the script drift |

Every intake is synthetic: it can go in the public repository, in records and in recorded transcripts. A real anonymised intake of a pilot partner is added as a case only on a server, never to the repository (spec 30).

Each phase review gate is approved by the user `bench` as soon as its stage ends `done`, so the gated flow runs unattended. A rejection with comments (a revision run) is not scripted yet (section 9).

## 3. `masterba bench run`

```bash
uv run masterba bench run --case timesheet-ja --case expense-en --model M [--qa-model M2] [--test-model M3] \
  --repeat 3 --out benchmarks/results/2027-01-05-M [--prices prices.json] [--transcripts] [--work DIR --keep-work]
```

`--case` is repeatable; `--all` takes every case of `--cases` (default `benchmarks/cases`). For each case and each repeat the command:

1. prepares a new work tree in a scratch folder (as `doctor --init`) and a project `PRJ-001` with the case's language and `config`, review gates on;
2. runs the case's stages in order with the models given, approving each gate; a stage that does not end `done` ends the chain, and the later stages are recorded as not run;
3. writes the run's folder, `<out>/<case>/run-<n>/`:
   - `record.json`, section 4;
   - `documents/<DOC>.v<N>.md`, every stored document as Markdown (spec 31), for the reviewer;
   - `scores.json`, the empty score form of section 5;
   - with `--transcripts`, `transcripts/<stage>/`, the transcripts of each stage's run, which a replay needs (section 6);
4. deletes the scratch work tree unless `--keep-work`.

`<out>/batch.json` holds what the runs share: the date, the commit of MasterBA (`git describe`, when it runs from a clone), the models, the cases and the repeat count. The command prints one JSON line per run and the path of the batch. It refuses an `--out` that already holds a batch.

No model is called by anything else than the stages themselves. Each model the command gives a stage is wrapped to count, per model, the calls, the new input, the input read from the cache and the output tokens, and the answers that could not be read, which are charged too (gap B3).

## 4. The record of a run

`record.json`:

- `case`, `run` (1 to N), `intake_sha256`, `models` (writer, QA, tester), `started`, `seconds`;
- `result`: `done` when every stage of the case ended `done`, else the first stage that did not, with its status;
- per stage: `status` (`done`, `escalated`, `waiting_for_input`, `failed` when the stage raised, `not run`), `run_id`, `rounds`, `issues_raised`, `issues_resolved`, `escalations`, `gate_errors` (messages of the gate in the run's mailbox), `qa_rules` (QA issues by checklist id, downgrade notes left out, as `qa_issue_stats.py` counts them), `customer_questions`, `tokens_used` (the team's count), `tokens` (`calls`, `input_new`, `input_cached`, `output`, `unusable` per model), `cost` per model with `--prices` (the format of `.masterba/prices.json`, spec 56), `seconds`;
- per stored document, the figures of `masterba quality`: items, upstream and downstream traced, missing sections, style findings by rule, open questions;
- `intake_lines_uncovered`: the intake lines the BRD does not cite (the BRD stage's `uncovered_lines`).

A citation the gates find invalid never reaches a stored document, so invalid citations show as gate errors, not as a share.

## 5. The reviewer's scores

`scores.json` lists every stored document with the five criteria of the rubric of `docs/pilot/scoring-checklist.md` and `masterba quality` (`completeness`, `correctness`, `testability`, `wording`, `structure`), each `null` until a reviewer writes 1 to 5, a `notes` line per document, and `reviewer` and `date`. The reviewer reads the Markdown documents of the run folder.

Only a person's scores count toward the pass level. A model pre-score is left for later (section 9); when it comes, it is kept apart from the reviewer's scores.

## 6. Replay of a recorded run

```bash
uv run masterba bench replay benchmarks/recordings/timesheet-ja [--cases benchmarks/cases] [--work DIR]
```

A recording is a run folder of section 3 written with `--transcripts`. The replay runs the case again in a scratch work tree; every model call of a stage is answered from that stage's transcripts by `ReplayLLM` (spec 53), in order, with no model and no token. It prints and writes `replay.json`: per stage, how the replay ended (`finished` or `diverged`), the calls answered, the records left, the first difference, and the characters of the requests then and now; then whether each stage ended as recorded. It exits 0 when every stage finished with no record left and ended with the recorded status, and 1 otherwise. It refuses a recording whose intake is not the case's intake any more (`intake_sha256`).

To make this possible, a document stage's transcripts now mark an answer that could not be read: `RecordingLLM` logs `<tool>-unusable` with the reason when the call raises `LLMOutputError`, which `read_record` reads as an unreadable answer (spec 53 section 2). The implementation stage keeps its own marker and does not log twice.

**In CI.** `tests/bench/test_recordings.py` replays every folder under `benchmarks/recordings/`. A change of the harness that makes a stage ask other calls, or end otherwise, on recorded answers fails the test. A change meant to do so refreshes the recording with a new paid run, or records in the recording's `accept.json` which stages may diverge and why; the test then only checks that nothing else changed. With no recording yet the test is skipped.

## 7. `masterba bench report`

```bash
uv run masterba bench report benchmarks/results/2027-01-05-M [--against benchmarks/results/2027-01-01-M0] [--out report.md]
```

Markdown, with no model call. Per case, over its runs:

- the chain's done rate (`2/3`) and each stage's done rate;
- the mean of rounds, gate errors, QA issues and customer questions per stage, and the five most frequent QA rules;
- the mean tokens per run, by model and by kind, the mean cost with prices, the mean duration;
- the mean document figures of the last stored documents (items, traced shares, missing sections, style findings);
- the reviewer's mean score per criterion and overall, the lowest score, the runs scored, and the pass level of `benchmarks/thresholds.json` (lowest score, average score, missing sections, chain done rate; the suggested levels of the scoring checklist section 0 as defaults). A case is `pass`, `fail` or `not scored`; the human levels apply only when every document of the case's runs is scored.

With `--against`, a table per case puts the other batch's figures, this batch's figures and the change side by side: chain done rate, tokens, cost, gate errors, QA issues, the reviewer's average.

## 8. Acceptance

1. A chain run with scripted models through `bench run` writes a batch with the record, the documents and the score form of each run, and counts tokens per model, unusable answers included.
2. `bench report` of a scored and an unscored batch, and `--against`, print the figures of section 7; the pass level uses human scores only.
3. A run recorded with `--transcripts` replays with no model call, every stage `finished` with the recorded status; a harness change that adds a call is reported as `diverged` with the call it asked.
4. **Baseline, waiting for the owner's yes:** `bench run --all --repeat 3` of the current `main` on the model the owner chooses, about 2.5 million tokens for the two Japanese cases of the 2026-11-03 size (421,345 tokens per chain, 3 runs each), more with `expense-en` and `large-ja`; the batch and its report committed under `benchmarks/results/`, one run per case kept as a recording under `benchmarks/recordings/`, the reviewer's scores filled in. After it, the supported-models table of the README (gap B4) is filled from the batch.

Acceptance 1 to 3 were checked on 2027-01-01 with scripted models (`tests/bench/`, `tests/test_cli_bench.py`); 4 waits for the owner.

## 9. Open points

1. Scripted rejections: a case could list a gate's comments, so the revision run of spec 15 is measured too.
2. Customer questions: a stage that waits for an answer ends the chain. A case could carry answers to the questions it is known to raise.
3. A model pre-score of the rubric, stored apart from the reviewer's scores.
4. The implementation stage is not in the benchmark; `impl-estimate` (spec 57) and the run report cover its cost.

## 10. Tests

- `tests/bench/test_cases.py`: reading a case (defaults, a bad stage, a config field `ProjectConfig` refuses, a missing intake), the four committed cases load.
- `tests/bench/test_tally.py`: tokens per model and kind, unusable answers charged, the cost with a price table.
- `tests/bench/test_run.py`: a scripted chain through `run_batch`: records, documents, score form, gates approved, a stage that escalates ends the chain, a refused `--out`.
- `tests/bench/test_report.py`: means and rates, top QA rules, human scores and pass levels, `not scored`, the comparison table.
- `tests/bench/test_replay.py`: a recorded scripted run replays `finished` with no model call; a changed harness is `diverged`; a changed intake is refused; `accept.json`.
- `tests/bench/test_recordings.py`: every committed recording replays.
- `tests/team/test_workspace.py` (or the nearest file): `RecordingLLM` marks an unusable answer.
- `tests/test_scripts.py`: `make_large_intake.py` writes the committed intake, with 300 or more requirement lines.
- `tests/test_cli_bench.py`: the commands' arguments and exit codes.
