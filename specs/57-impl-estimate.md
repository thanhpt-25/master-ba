# Spec 57: an estimate of an implementation run from its design and from the runs before it

Status: v0.1 (2027-01-01). From the review of the harness after the car booking run (`社用車予約管理`, RUN-0005 on a copy, 2026-12-25 and 26), item 4. Builds on spec 47 section 3 (the ledger and the call totals of the report). Direction of the owner: true root cause first, a small targeted change, nothing that works today may regress.

## 1. What was found

The budget a person approves for an implementation run (`impl_token_budget`) is a guess by hand. In the car booking run the guesses were far off: about 9 million for the project became about 15.8 million; 10 slices were expected and the plan had 20; the code of the change of 乗車人数 was estimated at 0.9 to 1.15 million and had used 1.31 million when it was half done.

**Cause.** Every finished run writes in its report what each slice and each stage cost (`calls`, spec 47 section 3) and which test cases each slice holds, but nothing reads those numbers back to estimate the next run.

## 2. The measures

A measure comes from the report of a finished run (`code/reports/RUN-####.json`) that has call totals, in any project of the work tree:

- **A slice**: its tokens (input and output of the calls of that slice) per UT case of the slice. A slice with no UT case counts as one case.
- **The system step**: the tokens of the stage `system` per IT or ST case of the run.
- **Before the slices**: the tokens of the stages `readiness` and `plan`, once per run.

Reports written before spec 47 have no call totals and give no measure.

## 3. The estimate

`masterba impl-estimate --project PRJ-###` prints, without a model call:

- `low` and `high` for the run: the slices, the system step and the part before the slices, each priced at the first and the third quartile of its measures (with one measure, that one for both);
- the same per part, and per slice when the project has a slice plan (the plan of its last run, a stopped run's plan included); without a plan the slices are estimated from all UT cases together;
- the counts it used (UT, IT and ST cases, slices) and the measures (runs, slices);
- `budget`, `impl_token_budget` of the project, and `fits`: `yes` when `high` is within it, `maybe` when only `low` is, `no` otherwise.

With no measure in the work tree it says so and exits with 3.

## 4. While the run runs

After each green slice, when the work tree has measures, the run's log gives the estimate of what is left: the slices not yet built and the system step, priced as in section 3, with the slices this run has built so far added to the measures (`RUN-0005 estimate of the rest: 2100000 to 3400000 tokens`). A run that spends faster than its measures is seen before it stops on a limit.

## 5. Limits

- The estimate counts test cases, not the size of the code: a slice with few cases and many screens costs more than its measure says.
- Measures from another stack or another kind of project may not fit; the printout names the runs it used.
- It estimates tokens; what they cost follows from spec 56.

## 6. Tests

- `tests/impl/test_estimate.py`: measures from a report (a slice, a slice with no UT case, the system step, the part before the slices; a report with no call totals), the quartiles, an estimate per slice with a plan and by all UT cases without one, `fits`.
- `tests/pipeline/test_impl_estimate.py`: `masterba impl-estimate` with no measure (exit 3) and after a finished run, per slice of its plan; the line of the estimate of the rest after each green slice, from the slices the run has built.
