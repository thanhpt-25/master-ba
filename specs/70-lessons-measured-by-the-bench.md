# Spec 70: the benchmark measures whether the lessons help

Status: v0.1 (2027-01-02). Last step of the plan for a memory of lessons (the feasibility review of 2027-01-02). Builds on spec 17 (the quality benchmark), spec 68 (the ledger) and spec 69 (approved lessons). It adds what the measurement needs; the paid batches themselves are made only on the owner's word. Direction of the owner: true root cause first, a small targeted change, nothing that works today may regress.

## 1. What was found

Spec 69 puts approved lessons into the prompts, but nothing says whether they help: `lessons list` only gives a sign. A replay of a recorded run (spec 53) stops at the first request that differs, so it cannot measure a prompt change. The benchmark of spec 17 already runs the document stages on fixed cases and compares two batches, but it does not know which lessons a run had, it counts QA issues of all rounds together, and a lesson cannot be proposed from a batch.

## 2. What a run records

- `StageRecord.first_round` (per stage): the ledger keys of spec 68 raised in the stage's first round, by role (`{"writer": ["qa: SRS-02", "gate: ..."]}`), read from the run's mailbox as the ledger reads it.
- `RunRecord.lessons`: the keys of the approved lessons the run's prompts had, by stage and role (`["SRS writer qa: SRS-02", ...]`); empty when it had none.

## 3. Lessons in a batch

`masterba bench run ... --lessons FILE` copies a lessons file (`lessons/lessons.json` of a work tree, spec 69) into each run's scratch work tree, so the approved lessons in it reach the prompts of the run as they would in a project. Without `--lessons` the scratch work tree has none, and the runs are as before this spec (the recordings of `benchmarks/recordings` replay unchanged). `batch.json` keeps the SHA-256 of the file (`lessons_sha256`), or null.

## 4. Lessons from a batch

`masterba lessons propose --batch DIR [--hold-out CASE]` proposes lessons (spec 69 section 3) from the first-round keys of a batch's records instead of the work tree's runs: each record is a run and its case is its project, so the threshold "3 first-round runs in 2 projects" reads "in 2 cases". `--hold-out` leaves a case out (repeatable), so it can show whether the lessons help on a case they were not drawn from. The lessons go into the work tree's `lessons/lessons.json` as pending; a person approves them as usual.

## 5. The comparison

`bench report B --against A` adds a section **Lessons** when either batch ran with lessons:

| Measure | A | B | Change |
|---|---|---|---|
| first-round keys with a lesson, per run | | | |
| first-round keys without a lesson, per run (control) | | | |

- The keys "with a lesson" are those of `RunRecord.lessons` of batch B (the later one), in the stage and role the lesson is for; the same keys are counted in A.
- Per case too, so a held-out case reads on its own.
- `thresholds.json` may give `lesson_drop` (default 0.30): the section says `lessons help` when the keys with a lesson fall by at least that share, the total tokens per run do not rise and the reviewer average does not fall; otherwise `not shown`.

## 6. The procedure (paid)

1. Batch A: the four cases with no lessons, each at least twice (`--repeat 2`). One chain of each case once is about 2.5 million tokens (`timesheet-ja` used 421,345 on 2026-11-03, `large-ja` is about four times that), so a batch of two is about 5 million. This is also the baseline spec 17 left for later.
2. `masterba lessons propose --batch A --hold-out <one case>`, then approve the lessons worth keeping.
3. Batch B: the same cases with `--lessons <work tree>/lessons/lessons.json`: about the same tokens, so about 10 million for A and B together (about 5 million with `--repeat 1`, which measures less).
4. `masterba bench report B --against A`, and the reviewers' scores of both batches.

The implementation side of the plan (spec 67) is measured on the reference project (spec 47): one implementation run with `impl_carry_notes` 0 and one with the default, about 835 thousand tokens each, comparing `gate_failures`, `review_rounds` and `repeated` per slice in the two reports.

## 7. Limits

- Two runs per case is little; the control keys show how much the runs vary by themselves.
- A lesson drawn from the same cases it is measured on flatters itself; the held-out case is the honest figure.
- QA issues can fall because the writer learned to please QA; the reviewer average must not fall.

## 8. Tests

- `tests/bench/test_bench_lessons.py` (scripted models): a run records `first_round` by role; `--lessons` puts an approved lesson into the writer's system prompt (not QA's, not the SRS writer's) and `RunRecord.lessons`, and `batch.json` its SHA; without it nothing changes; the counts with and without a lesson, the verdict, the section per case and none without lessons.
- `tests/lessons/test_lessons_batch.py`: rows from a batch's records, the hold-out, propose from a batch.
- `tests/test_cli_bench.py`, `tests/test_cli_lessons.py`: the new options.
- The recordings of `benchmarks/recordings` still replay.

## 9. Acceptance

- [x] Sections 2 to 5 built, with the tests of section 8.
- [x] The full suite, ruff, ruff format and mypy strict pass as on main; coverage stays above the floor (2263 passed, 97.03 %).
- [ ] The paid batches of section 6, on the owner's word.
