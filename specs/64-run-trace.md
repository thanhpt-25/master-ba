# Spec 64: one run, followed across its agents

Status: v0.1 (2027-01-02). Third item of the owner's list of 2027-01-02 ("Đồng ý. Tự làm tự merge từ 1 đến 5"), planned in the comparison with the enterprise AI architecture video of 2027-01-01, where the number 64 was kept for it. Builds on spec 04 (the run workspace `runs/RUN-####/`), spec 47 section 3 (the ledger of the implementation calls, `calls.jsonl`), spec 56 (tokens by kind and model) and spec 37 (the stall signs of the loops). No model is needed to build or check it: the tests run with `FakeLLM`.

## 1. What was found

A run of a document stage leaves its summary, tasks and mailbox (committed) and its transcripts (local). A run of the implementation stage adds `calls.jsonl` and `stops.jsonl` (local). None of them says, for the run as a whole, who called a model when, how long it took, what it cost in new, cached and output tokens, and why a role was called again. The transcripts have the text but no time, no tokens and no model; the mailbox has the reasons but no cost; `calls.jsonl` has the cost of the implementation calls only, no time of day, and stays on the machine that ran it.

**Cause.** Each record was added for one question (what was said, what was decided, what the build paid for). Nothing joins them per call, and the document stages record no call at all.

## 2. The trace (`runs/RUN-####/trace.jsonl`)

One JSON object per line, appended while the run runs, in the order things happened. Every line has `kind` and `at` (UTC, ISO 8601 with milliseconds). The lines hold **numbers, names of roles, tools, models and ids only**: no prompt, no answer, no document text, no test name, so the file is committed with the run record (section 4).

| kind | written by | fields |
| --- | --- | --- |
| `open` | `Team.open`, `Team.reopen` | `run`, `project`, `stage`, `trigger`, `resumed` |
| `round` | `Team.begin_round` | `round` |
| `call` | one model call (section 3) | `role`, `model`, `tool` or `step` and `slice`, `round` or `attempt`, `chars`, `input_new`, `input_cached`, `output`, `seconds`, `result` |
| `gate` | `Stall.gate` (both document loops) | `role`, `errors` |
| `review` | `Stall.reviewed` | `artifact`, `blocking` |
| `refused` | `RunLedger.refused` (implementation) | `role`, `result` |
| `finish` | `Team.finish` | `status`, `rounds`, `tokens` |

`result` of a call is what the call gave at once: `accepted`, `unreadable` (an answer that did not fit, its tokens still counted) or `no answer`. A later `gate` line with errors for the same role, or a `refused` line, turns the last accepted call of that role into `gate failed` (or the given result) when the trace is read, the same rule as `RunLedger.refused`. A `review` line with blocking issues is the reason the next round calls the writers again.

`model` is the model the call was sent to: the wrapper's model name where the stage knows it (implementation tiers), otherwise the name the client holds (`llm/naming.model_name` looks through the wrappers); empty for `FakeLLM` and replays.

## 3. Where a call is written

At two places, so no agent is changed:

- **Document stages and everything that goes through `RecordingLLM`:** the recorder writes the `call` line after the call returns or fails, with the role it was built for (`writer`, `designer`, `tester`, `qa`, `reviser`, `conflicts`), the tool name and the team's round.
- **The implementation stage:** `RunLedger` (`_Measured`) already measures every call of the stage, also those that do not go through a recorder (the decision agent, the reviser and reviewer of a propagation inside the run). It writes the `call` line beside its `calls.jsonl` row, with `step` (readiness, plan, slices, redo, early, system, decision), `slice` and `attempt`. A recorder whose model is measured by a ledger writes nothing, so no call is counted twice.

The tokens of the trace are therefore the tokens of `calls.jsonl` for an implementation run (spec 56's `token_split` of both is the same) and the tokens the team charged for a document run (`team-summary.json` `tokens_used`).

## 4. Kept with the run

`Team.finish` commits `trace.jsonl` with the summary, tasks and mailbox. A line written after the last commit (a decision between two resumes) is committed by the next finish of the run. A resumed run appends to the same file: its `open` line has `resumed` above 0.

## 5. Reading a trace

`tracing/view.py`:

- `read_trace(run_dir)` reads the lines (a line cut by a crash is skipped).
- `summarize(rows)` gives the run (`run`, `project`, `stage`, `status`, `resumed`), the calls, the split of spec 56 for the run and per model, the seconds spent in calls and from the first to the last line, and the calls grouped **by part** (the step of an implementation run, or the round of a document run) and **by role**: calls, refused, tokens by kind, seconds.
- `timeline(rows)` gives each call with its offset from the start of the run, its round (from the last `round` line when the call has none) and its final result, with the `gate`, `review` and `round` lines between them.

`masterba run trace RUN-#### --project PRJ-###` prints the timeline and the sums as text; `--json` prints the summary and the timeline as JSON. A run with no trace (made before this spec) exits 3 with a message.

The dashboard: `GET /projects/{pid}/runs/{run_id}` adds `trace` (the summary and the timeline) when the run has one, and the run view of the Activity page shows two tables, the calls by role and the timeline.

## 6. OpenTelemetry

`masterba run trace RUN-#### --project PRJ-### --otlp FILE` writes the trace as OTLP JSON (`ExportTraceServiceRequest`, `resourceSpans`), which any OpenTelemetry collector accepts on its `/v1/traces` endpoint. Off by default: nothing is sent anywhere, and no new package is needed.

- One trace per run: the trace id is the first 32 hex digits of SHA-256 of `project/run`, so the same run gives the same id on every export.
- A root span `masterba <stage> <run>` from the first line to the last; one child span per call, named `<role> <tool or step>`, with the attributes `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `masterba.input_cached`, `masterba.role`, `masterba.round`, `masterba.slice`, `masterba.result`; a call that was not accepted has the status `ERROR`.

## 7. What is not changed

- `calls.jsonl`, `stops.jsonl` and the transcripts stay as they are, and local.
- No token limit or budget reads the trace.
- The benchmark of spec 17 does not read the trace yet; its records keep their own tally.

## 8. Tests

- `tests/tracing/test_trace.py`: the lines and their fields; no prompt or answer text in the file; a gate line turns the last accepted call into `gate failed`; a refused line; the round of a call; the summary by part, role and model; a cut line is skipped; `model_name` through wrappers.
- `tests/tracing/test_runs.py`: a BRD run with `FakeLLM` has a trace whose tokens equal the summary's `tokens_used`, with an `open`, `round`, `gate`, `review` and `finish` line, committed; a resumed run appends; an implementation run with `FakeLLM` has the same split as `calls.jsonl` and no call twice.
- `tests/tracing/test_otlp.py`: the OTLP JSON: one trace id per run, the root and one span per call, times in nanoseconds, the attributes and the error status.
- `tests/test_cli_trace.py`: `masterba run trace` text, `--json`, `--otlp`, exit 3 without a trace.
- `tests/api/`: the run endpoint returns `trace`; `frontend/test/`: the two tables of the run view.
