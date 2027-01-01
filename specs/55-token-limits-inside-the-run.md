# Spec 55: the run keeps its own token limits per slice, and stops cleanly on request

Status: v0.1 (2027-01-01). From the review of the harness after the car booking run (`社用車予約管理`, RUN-0005 on a copy, 2026-12-25 and 26), item 3. Extends spec 37 section 3 and spec 47 sections 5.2 and 6.10. Direction of the owner: true root cause first, a small targeted change, nothing that works today may regress.

## 1. What was found

The implementation stage has one limit, `impl_token_budget`, for the whole run. It is read when the run is opened or resumed; a raised budget reaches a run only through a stop and a resume.

During the car booking run the operator kept two more rules by hand, outside MasterBA: stop when one slice passes 700,000 tokens, and stop when the last three slices average more than 400,000. The process watching the run sent `SIGTERM` when a rule was met. The budget was raised five times (7.5, 11.5 and 13.5 million for the build, 2.3 million for the change of 乗車人数, and a proposed 3.1 million), each time through a stop and a resume.

| What the rules outside the run cost | Where |
|---|---|
| A stop in the middle of SL-10: its half-written code was not kept | spec 44 section 10.2 |
| A stop in SL-14 while the coder worked on a finding of the review: the fix and the ST run were paid again | spec 47 section 5.2 keeps the green state, not the fix |
| Five stops and resumes only to raise the budget; the run waited for a person each time | |

**Cause.** The harness knows what each slice costs (the ledger of spec 47 section 3 has a line per call with its slice) and it checks the run budget before every call (spec 37 section 3), but it has no limit per slice, reads its limits once, and has no way to be asked to stop other than a signal at any moment.

## 2. The limits

Four settings of `project.json`, next to `impl_token_budget`. `null` means no limit; every one is `null` by default, so a project that sets none runs as today.

| Setting | What it limits |
|---|---|
| `impl_slice_token_limit` | the tokens of one slice |
| `impl_slice_average_limit` | the average of the last `impl_slice_average_window` slices built (default 3, at least 2) |
| `impl_system_token_limit` | the tokens of the system step (IT, ST, the review of the system step) |
| `impl_token_budget` | the whole run, as today |

**What a part costs.** The tokens of a slice are those of the ledger lines of that slice (stages `slices` and `early`), over every resume of the run. A slice that a Decision Record builds again (stage `redo`) is a part of its own: what the first build cost does not count against the redo. The system step is the lines of stage `system`. The design reading, the architect and the decision agent count only for the run budget.

## 3. When they are checked

- **Before every model call**, as the run budget is today: when the tokens of the current part plus the estimate of the role's next call (its last call, spec 37 section 3) would pass the part's limit, the run stops with `SL-07: token budget of the slice would be exceeded (690000 + ~40000 > 700000, impl_slice_token_limit)` or the same for `system`. A part already at its limit stops without an estimate.
- **After a slice is green**, when another slice is still to be built: when the average of the last slices built in this run (as many as the window; slices that cost nothing in this run, such as the ones a DR leaves untouched, are not counted) passes `impl_slice_average_limit`, the run stops before the next slice: `token budget: the last 3 slices (SL-05, SL-06, SL-07) cost 450000 tokens on average, over impl_slice_average_limit (400000)`. The rule is checked only when a slice has just been finished, so a resume builds at least one more slice before it applies again.

Each stop is a budget stop (spec 45 section 4): its reason is `budget`, its class `harness limit`, and a slice that was green when it stopped keeps its green state (spec 47 section 5.2). A stop inside the system step keeps its best state as any stop of that step does.

## 4. The limits are read again

At every check the run reads `project.json` again: `impl_token_budget` and the four limits of section 2. A limit raised while the run runs applies at the next model call, with no stop and no resume; a lowered one applies too. When a value changed, the run's log says so (`token limits read again: impl_token_budget 3000000 -> 5000000`). The file is read as it is on disk; committing the change stays the person's step, as today.

## 5. A stop on request

`masterba run stop --project PRJ-###` asks the running implementation run of the project to stop at its next safe point; `--cancel` withdraws the request. The request is the file `.masterba/stop` in the project's folder, gitignored like every `.masterba/` folder of a work tree.

- **Safe points.** Before a slice starts, at the start of the system step and before each fix or review of the system step. Nothing half done is paid for again after the resume: no slice is cut in the middle.
- **The stop.** `stopped on request before SL-08` (or `... in the system step`). Its reason is `requested`, with the advice "the run stopped where it was asked to; resume it when it should go on". The decision agent does not act on it (spec 45 section 2.1: a stop outside the team).
- **Once.** The request is removed when a run stops on it. A run started by `masterba run impl` (or the dashboard) removes a request left from before it started, so an old request never stops a new run.
- `SIGTERM` and Ctrl-C work as before.

## 6. What is not changed

- The design stages and their `team_token_budget`.
- The estimate of the next call, the 80 % warning and the stop on the run budget.
- The dashboard's settings form does not show the new settings yet; they are set in `project.json`.

## 7. Tests

- `tests/impl/test_budget.py`: the limits from a config, the part of a ledger line (a redo is its own part, early lines of a redo go to the redo), the stops of a part and of the average, the stop request file.
- `tests/pipeline/test_impl_limits.py`: a slice that would pass its limit stops before the call and the stop is a budget stop; a limit raised in `project.json` while the run runs lets it go on with no resume, and the log says so; the average of the last slices stops before the next slice and not after the last; the system step stops on its own limit; a stop request stops before the next slice and is removed, a request left from before the run does not stop it, and `masterba run stop` writes and cancels it.
- `tests/impl/test_stops.py`: `requested` is a reason of its own, outside the team, with its advice in the web app.
