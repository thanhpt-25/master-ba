# Spec 47: Fail early, spend once (Implementation phase)

Status: draft. Extends specs 44 and 45. Direction of the owner (2026-12-24): improve the way of working so that runs are not repeated and do not cost so much; refactor the harness where that is needed.

## 1. Why the runs cost so much

RUN-0025 (HRM, 20 slices, on a copy) used 23.91 million tokens and has not reached `done`. Its last state: 20/20 slices, IT 19/29, ST 2/52. The causes below are read from the code and from the findings of spec 44 sections 10.2 to 10.49.

| # | Cause | Where it is in the harness |
|---|---|---|
| C1 | IT and ST run for the first time after the last slice. A mistake in the first slice (sign-in, roles, seed) is seen after every other slice is paid for. | `run_impl` calls `run_system` after `run_slices` |
| C2 | Gaps of the design are found by failing code. The missing way to create the first HR account led to a chain of DRs, each with re-run slices. | nothing reads the design for feasibility before the architect |
| C3 | One broken setup fails every ST case, and each attempt of the coder runs all of IT and ST again. | `_fix` ends with `_run` over all cases |
| C4 | The stop on "no gain" is kept by a person or a script outside the harness, per resume. | `run_system` counts attempts, not progress |
| C5 | Defects of the harness itself (colour codes, masking, error codes read as roles) are found in paid runs. Their cost is the slice that stalls on them. | gates are tested with hand-written samples only |
| C6 | A run starts without knowing that the models answer. | no check of the models at the start |

Sections 10.2 to 10.49 fixed single symptoms. C1 to C6 are the order of the work, so they are changed here.

## 2. Order of a run after this spec

1. **Preflight** (section 3): models answer, sandbox answers. No token of the run is spent before.
2. **Design readiness** (section 4): one review of the design; gaps are settled together, before the architect.
3. **Slices with early IT and ST** (section 5): the sign-in slice first, and each case runs as soon as the slices it needs are done.
4. **System step** (section 6): only what is still failing, by cause, with a stop on no gain.

## 3. Preflight and a check without a model (PR 47.1)

- `run impl` sends one small forced-tool request to every distinct model of the tiers before it opens or resumes the run. A model that does not answer stops the command with the reason `unreachable` and the name of the model; no run is opened and no checkpoint is touched. The probe has its own deadline of 60 seconds.
- `masterba impl-check --project PRJ-###` runs the type check, lint, unit tests, code gates, IT and ST on the workspace as it is, **with no model call**. It prints the results per level and the failures grouped by cause (section 6.1). It writes nothing to the project.
- Working rule: after a change of the harness, `impl-check` on the stopped workspace comes first. A paid resume starts only when the check shows that the cause of the last stop is gone, or that only a model can remove it.

## 4. Design readiness (PR 47.2)

Before the architect of a new run, and before the first resume of a run that has no readiness result, one call of the strong tier reads the Basic Design, the Detail Design and the IT and ST cases against a fixed checklist:

1. The first account of every role: who creates it, from what, and whether that needs data only another role can create (a circle is a gap).
2. For every kind of data the ST cases start from: an API or a seed that creates it, and a role that may call it.
3. Every error the test cases expect: status and body are defined.
4. Every environment value a test needs is named.
5. Cases that cannot be automated in the sandbox (uptime over days, backup and restore, load beyond the sandbox) are listed as **manual**.

The answer is a list of gaps, each with the design items it concerns. Code checks that the items exist. The decision agent settles the gaps **in one decision step**: one DR for all of them, propagated once, under the fail-closed checks of spec 45. A gap it may not settle stops the run here, before any code is paid for.

Manual cases are not given to the e2e writer, are not failures, and appear in the report and the test specification as 手動 with the reason. A case is manual only when it matches item 5; the count is shown in the report so that it is not a way to hide failures.

## 5. Early IT and ST (PR 47.3)

- The architect's gate requires a **first vertical path**: the slices for sign-in, the accounts of the roles and one screen come before the others, as far as their dependencies allow.
- When a slice is done, the IT cases whose owner slices are all done are run. A failure belongs to this slice and is fixed with this slice's brief, not later with the brief of the whole system.
- After the first vertical path, the e2e writer writes `support` and one **smoke case**: sign in as each role and create the start data. The run does not go on to the next slice while the smoke case fails. ST cases of later screens are written and run when their slices are done.
- The system step then holds only cross-slice cases and what regressed.

## 6. The system step spends by cause (PR 47.4)

### 6.1 Causes

Failing cases are grouped by a signature: the level, the step that failed (setup or the case itself) and the message without ids, numbers, dates and quoted values. The coder gets one cause, with the cases it explains, instead of a group of cases.

### 6.2 Run the few, then the many

The sandbox takes an optional list of test case ids. After a fix, one or two cases of the cause run first. All IT and ST run only when these pass, so the check for regressions stays.

### 6.3 Stop on no gain

- The step keeps the workspace with the most passing cases. A stop restores that state, never a worse one.
- Two fixes in a row without a higher count of passing cases end the step with the causes that are left. The count is kept in the checkpoint, so a resume does not start it again unless the design, the harness version or the models changed.
- The report shows tokens per stage (readiness, slices, slices re-run for a DR, system) and per cause.

## 7. The harness is tested without paid runs (PR 47.5)

- **Recorded runs.** Real outputs of a stopped run (sandbox output, model answers, changed files), with secrets masked, are kept as test fixtures under `tests/fixtures/recorded/`. Each new finding adds its record first; the gate must fail on it before the fix. The findings of 10.45, 10.47 and 10.48 are the first records.
- **A small reference project.** Two roles, one master, one transaction, one screen each, about four slices and ten ST cases. A change of the harness is proven there before a run on a large project.

## 8. Refactoring

`team/impl_system.py` and `team/impl_loop.py` hold the loop, the briefs, the gates and the fixes of 48 findings together. They are split along the lines above, with no change of behaviour in the split itself:

| New module | Holds |
|---|---|
| `impl/preflight.py` | model and sandbox probes |
| `impl/readiness.py` | checklist, gate, manual cases |
| `impl/causes.py` | signatures, grouping, gain |
| `team/impl_briefs.py` | the briefs of the coder and the writers |
| `team/impl_system.py` | only the loop of the system step |

Each split is a commit of its own, and the existing tests pass unchanged.

## 9. Delivery

| PR | Content | Done when |
|---|---|---|
| 47.1 | Preflight, `impl-check`, `impl/causes.py` | a dead model stops the command before a run is opened; the check runs on a stopped workspace with no model configured |
| 47.4 | System step by cause, selected cases, best state, stop on no gain | a fake run with one cause behind many cases runs the few first; a worse state is never kept |
| 47.2 | Design readiness, one DR for all gaps, manual cases | the HR account circle is found on a design that has it, before the architect |
| 47.3 | Early IT and ST | a sign-in fault stops the run at the first path, not after the last slice |
| 47.5 | Recorded runs, reference project | the three records fail on the old gates and pass on the new ones |

47.4 comes before 47.2 because the stopped run RUN-0025 already has all its code and gains from it at once.

## 10. How the effect is measured

No saving is claimed here; it is measured. On the reference project, before and after: tokens to `done`, number of resumes, tokens per stage, and the slice at which the first IT and ST result is known. For RUN-0025 the measure is passing ST cases per million tokens from 23.91 million on.

## 11. Limits

- The readiness review is a model's reading; it will miss gaps. Section 5 is the second net.
- Early IT and ST cost sandbox time. Tokens are what is saved, not always wall-clock time.
- No rule here loosens a gate, a test or an access rule to raise the count of passing cases.
