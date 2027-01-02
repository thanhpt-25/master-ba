# Spec 67: what an earlier slice had to fix is told to the later slices of the run

Status: v0.1 (2027-01-02). First step of the plan for a memory of lessons (the feasibility review of 2027-01-02: a ledger of structured failures and lessons a person approves, not a separate retrieval agent). Builds on spec 44 (the TDD slices: section 4.5 the review, section 7 the code gates) and spec 47 (section 5.6 the findings handed to a later slice, section 6.4 the brief). Numbers 59 to 62 stay with the template plan of spec 58 and 64 to 66 with the plan after the architecture review, so this spec is 67. Direction of the owner: true root cause first, a small targeted change, nothing that works today may regress.

## 1. What was found

Within one implementation run the same mistake is made again in a later slice. A screen calls the API outside `ApiClient`, a file has no `@trace` header, a domain class imports the ORM: the code gates or the review stop slice 2 for it, the coder fixes it, and slice 5 makes it again and pays one more coder attempt and one more gate or review round for it.

**Cause.** A slice's brief shows its design, its test cases, the files it needs, the decisions in force and the findings an earlier review left for it (spec 47 section 5.6). It shows nothing of what the earlier slices of the run were stopped for and fixed. The coder of slice 5 sees the code of slice 2 as it is after the fix, not the rule it broke. The stack conventions (`stacks/*/conventions.md`) carry such rules, but they are written by hand after a run.

## 2. What is noted

A **fix note** is noted for a slice when something stopped the slice and the slice then finished:

- **a code gate problem** (spec 44 section 7): each problem of a failed gate report in the green step of the slice (`_gates_with_tests`). Its key is `gate:` followed by the problem without the path at its head (`path:` or `path:line:`) and with ids, numbers, dates and quoted values replaced as a cause signature does (`impl/causes.normalised`, spec 47 section 6.1), at most 120 characters. A failed coverage run (`the coverage run failed: ...`) is the sandbox, not the code, and is not noted.
- **a review blocker** (spec 44 section 4.5): each blocker of a review round of the slice, after normalising and settling. Its key is `review:` followed by the checklist id (`review: DDD-03`). A finding handed to a later slice (spec 47 section 5.6) is not a blocker of this slice and is not noted.

The note keeps the slice, the key and the text (the problem, or the line of the issue with its `Fix:`), at most 300 characters. A slice keeps one note per key, the last one.

The notes of a slice are kept with the slice while it runs and are added to the run's notes only when it finishes green and reviewed: a slice that stops has fixed nothing. The early cases and the system step note nothing.

## 3. What a later slice sees

The brief of the test writer and of the coder of a slice (`slice_brief`, after the part that is the same in every attempt of the slice and still above `STABLE_END`, since the notes do not change while the slice runs) gets, when the run has notes from slices finished before it:

```
## Fixed in earlier slices of this run

Earlier slices of this run were stopped for these and had to fix them. Do not make the same mistake here.

- (SL-02, SL-04) [DDD-03] frontend/src/screens/Orders.tsx: the screen calls fetch directly Fix: call the API through ApiClient
- (SL-03) backend/src/orders/application/order.service.ts: no @trace header in the first 5 lines (name the design items it implements)
```

- At most `impl_carry_notes` lines (project setting, section 5), one per key.
- Each line names the slices that noted the key, then the text of the last of them.
- Keys noted by more slices come first; among those, the key noted last comes first.
- A slice does not see its own notes (a slice built again for a DR may have some from the run before).
- The section is left out when there is nothing to show.

The review brief (which shares `slice_view`) is not changed: the reviewer checks the checklist, and the notes are about what the coder and the test writer write.

## 4. Counting repeats

`SliceStats` and the slice of the run report (`SliceReport`, `code/reports/RUN-####.json`) get two lists:

- `carried`: the keys shown in the brief of the slice;
- `repeated`: the keys of `carried` that the slice was stopped for all the same (a gate problem or a blocker with that key).

The team message of a green slice (`SL-03 green after 2 coder attempt(s) and 1 review(s)`) adds `, carried N, repeated M` when N is not 0. `repeated` staying near 0 over runs is the sign that the notes help; a key that keeps coming back belongs in the stack conventions, a checklist or a gate.

The notes of the run are kept in the checkpoint (`ImplProgress.carried`), so a resumed run shows them to the slices it still builds.

## 5. Setting

`ProjectConfig.impl_carry_notes` (0 to 20, default 5): the most lines the section of section 3 shows. 0 turns the feature off: no section, `carried` and `repeated` stay empty, and the briefs are as before this spec, so a run recorded before it replays (spec 53) as before. With the default, a replay of an older run stops at the first brief of a later slice that gets notes.

## 6. Limits

- The notes are from one run only; carrying them across runs and projects is the ledger and the approved lessons of the next specs of the plan.
- A key is as good as the normalising: two gate problems with one cause may get two keys, and the same key may hide two causes when the text differs only in quoted values.
- The benefit is not measured here. The measure is a run of the reference project (spec 47, about 835 thousand tokens) with and without the notes, comparing the gate failures and review rounds per slice; it costs model calls and is made only on the owner's word.
- The Excel code report and the dashboard tab 実装 do not show `carried` and `repeated` yet; the JSON report does.

## 7. Tests

- `tests/impl/test_carry.py`: the key of a gate problem (path and line removed, values replaced, cut), a failed coverage run not noted, the key of a review blocker, one note per key per slice, the order and the limit of the lines, no section without notes, the keys shown, the repeats, the notes to and from the checkpoint.
- `tests/pipeline/test_impl_carry.py` (with `FakeLLM` and `FakeSandbox`): slice 1 fails a gate once and then goes green, and the briefs of the coder and the test writer of slice 2 show the note while those of slice 1 and the review brief do not; a review blocker of slice 1 reaches slice 2; slice 2 failing the same gate counts a repeat in its stats and the run report, and slice 3 sees both slices on the line; `impl_carry_notes` 0 shows nothing; a slice that stops adds no note.

## 8. Acceptance

- [x] Sections 2 to 5 built, with the tests of section 7.
- [x] The full suite, ruff, ruff format and mypy strict pass as on main; coverage stays above the floor (2225 passed, 96.99 %).
- [ ] A run of the reference project with and without the notes (on the owner's word; it costs model calls).
