# Spec 35 — QA that converges: a question budget, test checks on the document, delta review

Status: v0.2 (2026-12-05), approved by the owner with the decisions of section 7, implemented. Sources: [04-srs-qa-and-team-runtime.md](04-srs-qa-and-team-runtime.md), [05-basic-design-and-tests.md](05-basic-design-and-tests.md), [11-hardening.md](11-hardening.md) (section 1.5), [13-customer-questions.md](13-customer-questions.md), [16-escalation-efficiency.md](16-escalation-efficiency.md), [33-design-depth.md](33-design-depth.md). Background: the assessment of spec-driven tools (GitHub Spec Kit, Kiro, BMAD, OpenSpec) of 2026-12-05, which recommended adopting three of their ideas here rather than taking any of them as a dependency.

## Goal

After spec 33 the design drafts are deep enough, but the Basic Design stage does not converge. The live run of 2026-11-30 (PRJ-001 copy, one gateway model as designer and QA) passed the depth gate in every round, then stopped `waiting_for_input` after 717k tokens with 28 customer questions (Q-0053..Q-0080), almost all raised by QA about IT/ST test steps. This spec makes that stage finish within a fixed question budget and a much smaller token count, without weakening the checks that matter.

Three ideas are taken from Spec Kit:

| Idea | Spec Kit source | Here |
|---|---|---|
| A fixed, ranked question budget | `/speckit.clarify` asks at most 5 questions, ranked by impact × uncertainty | Section 1 |
| A checklist tests the writing, not the implementation ("unit tests for English") | `/speckit.checklist` | Section 2 |
| Converge on what changed | `/speckit.converge`, OpenSpec deltas | Section 3 |

## Diagnosis

Read from the code at e6d602c:

1. **Customer questions pile up across rounds.** `qa_reviewer.review()` turns every issue with `customer_question: true` into a `QuestionDraft`, and `Team.offer_questions("qa", ...)` *appends* them to the run's list each round. Nothing removes a question QA asks again in round 2 or 3, and nothing limits how many there are (`OBJECTION_CAP = 10` applies only to objections of an escalated run).
2. **Test-detail points are allowed to become customer questions.** TS-01 asks for "steps (one operation per step)" and TS-02 for boundary cases. When the design leaves a step or a figure open, QA rule 6 tells the reviewer to send it to the customer. How a tester operates a screen, or which test data an IT case uses, is the SIer's own decision, not the customer's; asking the customer about it is noise. PR #42 fixed the same over-asking for UT-01 only.
3. **QA re-reads everything every round.** `review_design` and `review_tests` in `pipeline/basic.py` pass the whole `design_view` and the whole `cases_view`, and the tests review also gets the whole design again as upstream. Since spec 11 section 1.5 (`Team.settle`), a blocking issue that is new after the first review is downgraded anyway, so from round 2 a full re-read can only clear old blockers or add advisories. It costs as much as round 1. With ~78 項目定義 rows per Basic Design this is the largest share of the 717k tokens.
4. **TS-07 is a phrase check done by a model.** "正常に動作すること / 問題がないこと / works correctly" can be found by code.

## Non-goals

- No pre-writing clarify pass (asking the customer before the first draft) and no deterministic analyze report. Those are phase 2 of the assessment and get their own spec.
- No EARS sentence patterns and no per-project constitution (phase 3).
- No change to Spec Kit, OpenSpec or any other tool as a dependency.
- No change to the BRD and SRS checklists. The question budget (section 1) applies to every stage; delta review (section 3) only to `basic` and `detail` in this spec.
- No automatic answer or waiver of a question.

## 1. A question budget per run

### 1.1 Deduplicate

Customer questions raised by QA are keyed by `(checklist_id, ref)`. Within one run a key is recorded once: a later round that raises the same key replaces the text of the earlier draft and does not add a second question. `Team.offer_questions` gets a `key` per draft (or the QA source is stored as a dict by key); questions from other sources (writer, tester, scope questions) are unchanged.

### 1.2 Checks that may not ask the customer

`Check` gains `may_ask_customer: bool = True`. When it is false, an issue on that check with `customer_question: true` is not a customer question: `customer_question` is cleared, the issue keeps its severity (it is then an ordinary blocking or advisory point for the writer, with rule 7 still applying), and a mailbox note says `[TS-01] ref: not a customer question (test detail is decided by the tester)`. The QA prompt lists those checks as "do not ask the customer about these".

In `tests.toml` and `unit_tests.toml` every check except TS-05 and UT-04 (whether an item may be left untested, which can depend on the customer's scope) and the `*-KB` checks gets `may_ask_customer = false`. Design and requirement checklists keep the default.

### 1.3 The budget

`ProjectConfig` gains `qa_question_budget: int = 8` (between 5 and 10, owner decision 2026-12-05) and `qa_question_budget_by_stage: dict[DocType, int]` (same range), read like `team_max_rounds_by_stage`. The budget counts distinct keys (1.1) that QA may ask **in the run**, that is, questions that can stop the run as `qa_blocker` and that the writer is told are being asked, across all rounds and resumes.

When QA raises more questions than the budget allows:

1. Order the candidates: blocking (`qa_blocker`) before advisory, then QA's own order in the report (the prompt asks QA to list customer questions most important first, "the one whose answer changes the most of the draft").
2. Keep the first ones up to the remaining budget as questions, as today.
3. Every question beyond the budget is **deferred**, not dropped (owner decision: every question is an official customer matter): it is still written to the question ledger as an ordinary open question (origin `agent`, run id and ref recorded), it does not block (a blocking one becomes advisory), and it appears in the QA管理表 like any open question. The writer is told, as feedback, to keep the point marked 未定 / open in the draft, which spec 33 already requires for facts the input leaves open. The run record keeps their ids as `deferred_questions`.
4. The dashboard run view and the run's quality report list deferred questions under "deferred (over the budget)". There is no special action to raise them: they are already in the ledger and are answered like any other question.
5. **Answers are decisions.** Answering a question, deferred or not, records a clarification Decision Record exactly as spec 13 section 4 does today, so every answer is a traceable, official decision of the customer and reaches the agents as a confirmed fact on the next run.


### 1.4 Repair before waiting, and objections are not questions of a waiting run

The first live run on a copy of PRJ-001 (RUN-0026, 2026-12-05) stopped `waiting_for_input` at the first QA review: 5 customer questions within the budget, and 11 blocking issues the designer could fix itself. The run waited at once (spec 16), the designer got no round to fix its issues, and 10 of them were filed in the ledger as `qa_blocker` questions "Specify the missing detail or accept the draft as it is" (the escalation objections of spec 13 section 3). The customer was asked to settle what the designer should have fixed.

1. **Repair first.** When a review has blocking customer questions *and* blocking issues that name a change, the run does not wait yet. The issues go back to their roles as an ordinary round (the questions are already in the ledger and in `qa_asked`). The run waits only when the review has blocking customer questions and nothing else blocks. In the Basic and Detail loop the tests review is skipped in a round where the design has blocking issues of its own, as the tests would be written again anyway.
2. **No objections for a waiting run.** `waiting_for_input` records the customer questions only. QA objections are recorded as questions (spec 13 section 3) only when the run ends `escalated`.
3. The no-progress rule of spec 16 is unchanged: the same blocking set twice in a row still escalates.

Spec 16 decision 1 changes accordingly: a blocker that needs the customer ends the run as `waiting_for_input` once the other blockers are fixed.

### 1.5 What stays

Spec 16 is unchanged: a `qa_blocker` within the budget still checkpoints the run as `waiting_for_input`, and Resume after the answer continues the same run. Answered and withdrawn questions still count toward the budget, so a resumed run cannot ask five more.

## 2. Test checks that test the document

Following Spec Kit's rule that a checklist item asks "is X clearly specified?" and never "does it do X?", the `tests` checklist is rewritten so that it judges whether a tester can execute and judge each case from what is written, not how finely the steps are cut.

- **TS-01** (blocking) becomes, like UT-01 after PR #42: "Each case has a concrete precondition, input and steps a tester can follow, and an observable expected result a tester can judge OK or NG. Several related operations in one case or one step are acceptable when the expected result can still be judged; do not ask to split cases or steps only to make them finer. ST cases may be written at the level of a user scenario."
- **TS-02** (blocking) is limited to limits and error behaviours the design or SRS **states with a value or a named error**: "Where a design or SRS item states a limit with a value, or names an error behaviour, a boundary or error case exists. An open (未定) limit needs no boundary case and is not a question for the customer."
- **TS-07** leaves the QA checklist and becomes a deterministic check in `validate_test_draft`: an expected result that is one of a fixed list of empty phrases (正常に動作すること, 問題がないこと, 正しく表示されること, エラーにならないこと, works correctly, no problem, as expected) is a gate error naming the case. The list lives next to the gate and is unit tested.
- TS-03, TS-04, TS-05, TS-06 and TS-KB keep their text.

`unit_tests.toml` gets the same `may_ask_customer` flags (1.2); its texts were already fixed by PR #42.

## 3. Delta review from the second round

### 3.1 Scope

`ProjectConfig` gains `qa_scope: Literal["delta", "full"] = "delta"`. With `full`, everything stays as today.

With `delta`, the first QA review of an artifact (design, tests) in a run is full, as today. From the second review of the same artifact on:

- **Shown in full:** every item whose view line changed since the previous review of that artifact, and every item named by a still-open blocking issue.
- **Shown as an index:** every other item, as its ref and name only (one line), so QA can still see what exists and refs stay valid.
- **Upstream for the tests review:** the design view is shown the same way (changed design items in full, the rest as index lines) instead of the whole design view.
- **Prompt note:** "Only the items shown in full changed. Check them against the checklist and check whether each open issue listed below is fixed. Do not review the indexed items."
- The open blocking issues of the previous review are listed in the request so QA can mark them fixed by not reporting them again.

`item_counts` stays the full count, so `validate_report` accepts any ref of the draft. An issue QA reports on an indexed item is a new blocking issue after the first review, so `Team.settle` already downgrades it to advisory with a note.

### 3.2 Change detection

A view line is the text that `design_view`, `detail_view`, `cases_view` and `unit_cases_view` print for one ref. Two lines are compared after the same normalisation `diff/changes.py` uses. Refs are positions (`#item.N`), so an item inserted in the middle shifts the following refs and they count as changed; the review is then larger, never wrong. The previous view per artifact is kept in the team state and in the checkpoint, so a resumed run continues in delta mode.

### 3.3 Safety

- The deterministic gates (draft, depth, diagrams, citations, the new TS-07 check) still run on the whole draft every round, so coverage, ids, depth and language cannot regress unseen.
- When more than half of the items changed since the previous review, that review is full (a guard against a rewrite that QA would see only in pieces).
- Per review, the number of items shown in full is reported in the run progress (`delta review: N of M items shown in full`).

## 4. Measuring

Tokens per run, issues and the questions of the run are already in the run summary; the new figures are the deferred keys (`checkpoint.json`) and the delta line in the run progress, so two runs on the same intake can be compared.

**Live check (the gate for this spec):** the Basic Design stage of `tests/fixtures/intake/timesheet_ja.md` on a copy of PRJ-001, same models as the 2026-11-30 run, reaches `done` (accepted, or `waiting_for_input` with at most 5 questions and then `done` after they are answered) with fewer than 300k tokens in total. The result, with the per-review figures, is written into section 6 of this spec.

## 5. Acceptance criteria

- [x] The same `(checklist_id, ref)` customer question raised in two rounds of one run is recorded once (`Team.limit_questions`, which both team loops call).
- [x] An issue with `customer_question: true` on a check with `may_ask_customer = false` is recorded as writer feedback, not as a question, with a mailbox note.
- [x] With a budget of 5 and eight candidate questions (two blocking), the five first in order are asked in the run and three are deferred; a deferred blocking question does not stop the run. All eight are in the ledger and in the QA管理表. Resume does not reset the count.
- [x] A review with customer questions and designer-fixable blocking issues does not wait: the issues go back for a round, and the run waits in the first review with only questions left (both loops).
- [x] A `waiting_for_input` run records no QA objections as questions; an `escalated` run still does.
- [x] A budget outside 5 to 10 in `project.json` is rejected on load of the config.
- [x] Answering a deferred question records a clarification Decision Record like any other answer (an unchanged path: a deferred question is an ordinary open ledger question).
- [x] TS-07 phrases are found by the gate; the `tests` checklist no longer contains TS-07; checklist texts of TS-01 and TS-02 match section 2.
- [x] In `delta` mode the second QA request of an artifact contains the changed items and those of open blocking issues in full, and the rest as index lines; a test asserts the request text. In `full` mode the request is unchanged from today.
- [x] A review is full when more than half of the items changed.
- [x] Old `project.json` and run files without the new fields load with the defaults.
- [x] `docs/architecture/04-team-runtime-control-flow.md`, `07-customer-questions.md` and `11-code-map.md` describe the new behaviour.
- [x] The live check of section 4 is run and recorded (section 6: `done`, 0 questions, but 612k tokens, above the 300k gate).

## 6. Live results

**2026-12-05, Basic Design of PRJ-001 (timesheet), copy reset to 40698d9, `cx/gpt-6-luna` as designer, tester and QA, `team_max_rounds` 6, code fe107e5 (specs 35, 36 and 37).** Status `done` in 5 rounds, **612,403 tokens**, **0 customer questions**, no escalation. The 2026-11-30 run (spec 33 only) used 717k tokens and stopped `waiting_for_input` with 28 questions.

| Round | What happened |
|---|---|
| 1 | Design gate sent back once (one item missing four facets). |
| 2 | First QA: 8 blocking on the design, 3 on the tests. |
| 3 | QA raised 17 + 1 blocking; 16 + 1 downgraded as new after the first review (`Team.settle`, spec 11 section 1.5), 1 left. Two wireframes dropped by the tidy hook (spec 36). |
| 4 | Design revised; test gate failed (two SRS items with no ST case). |
| 5 | QA raised 9 + 2 blocking, all downgraded as new; accepted. |

Output: Basic Design 23 items, 2 diagrams; IT 10 cases, ST 48 cases.

Against section 4: the stage finished with no questions, but **the 300k gate is not met**. Delta review never applied: no QA request had an `(unchanged)` line, because the designer rewrites the whole design each round, more than half the item blocks change, and `delta_view` falls back to a full review. QA requests stayed at 100–150k characters; by transcript characters the designer, the tester and QA each took about a third of the run. 28 issues were downgraded as new after the first review, some of them substantive (a contradiction with an approved DR); they are in the run's advisory list, not fixed.

Follow-ups: designer revisions as patches (so delta review can apply), progress lines on the CLI (the delta and budget lines are only visible in the dashboard), and a review of what `Team.settle` downgrades.

## 7. Decisions of the owner (2026-12-05)

1. The question budget is between 5 and 10 per run (default 8), per stage if configured.
2. Every question QA raises is recorded in the ledger and printed in the QA管理表, within the budget or not, and its answer is stored as a Decision Record, because it is an official decision of the customer. The budget limits what stops the run, not what is kept.
