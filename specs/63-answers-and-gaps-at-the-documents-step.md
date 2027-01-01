# Spec 63: customer answers and design gaps are settled at the documents step

Status: v0.1 (2027-01-01). From the review of the harness after the car booking run (`社用車予約管理`, 2026-12-25 and 26), item 6. Builds on spec 07 (Decision Records and propagation, section 5.3 the order of DRs), spec 13 (customer questions: an answer is an approved `clarification` DR) and spec 47 section 4 (design readiness). Numbers 58 to 62 stay with the template work of spec 58's plan, so this spec is 63. Direction of the owner: true root cause first, a small targeted change, nothing that works today may regress.

## 1. What was found

**Answers.** 12 answers of the customer were each an approved `clarification` DR, and none was propagated while the documents were written. When the change DR-0014 had to run, spec 07 section 5.3 refused it until every older approved DR on the same documents was propagated, so the 12 answers went into the BRD and the SRS then, one DR after the other: about 403 thousand tokens, each document revised once per answer, and the change waited for all of them.

**Cause.** Each answer makes its own DR (spec 13 section 4), and propagation revises every affected document once per DR. Nothing puts answers that wait for the same documents into one revision, and nothing says when the last answer of a batch has come in.

**Gaps.** The design reader of spec 47 section 4 runs at the start of the implementation run. In the car booking run it found 5 gaps there, the decision agent settled them in a `design_gap` DR, and that DR was propagated through the Basic and the Detail Design and their test specifications before the architect could start: about 666 thousand tokens.

**Cause.** The gaps were in the design since the Detail Design stage ended, but nothing read the design for them until the implementation began. At that point a gap costs a DR, a propagation through every document below it and a new reading, where during the Detail Design stage it would have cost one more revision of the draft.

## 2. Answers go into the documents together

### 2.1 A merged answer DR

`questions/merge.py` `merge_answers(store, among=None)` puts the **waiting answers** into one DR, with no model call. A waiting answer is a DR that:

- is the DR of an answered question (`Question.dr_id`), so it is a `clarification` made by `answer_question`, never one made by an implementation run or from an escalated run;
- is `approved`, has a stored impact analysis and at least one affected document;
- has not begun to propagate (no `propagation` progress) and is not itself a merged DR.

With fewer than two waiting answers (among the DRs `among` names, when given) nothing is made. Otherwise the new DR is a `clarification`, approved at once:

- `description`: `Customer answers Q-0003, Q-0005, ... (DR-0003, DR-0004, ...)`;
- `decision`: one line per answer, oldest first: `Q-0003 (DR-0003): <question> -> <answer>`; the reviser reads it as it reads any DR;
- `impacted_items`: all items of the merged DRs, in order; the impact analysis is computed again for them;
- `approver`: the approvers of the merged DRs; `rationale` names the merged DRs;
- an extra `merges` lists the merged DRs.

Each merged DR is `closed` with an extra `merged_into`. Its question keeps its `dr_id`, so the ledger still shows which DR holds its answer.

### 2.2 What stays the same

- **Confirmed facts** (spec 13 section 5) still list each answer on its own line: a closed DR with an impact analysis counts as decided. A merged DR is not listed, so no answer is given twice.
- **Order** (spec 07 section 5.3): a merged DR takes the place of its oldest merged DR. `order_key` is that DR's id, and `unsettled_before`, `order_problem` and `propagate_many` compare and sort by it. A change DR made after the first answer still waits for the merged DR, and one made before all answers still goes first.
- Several waiting answers are merged only when they would be propagated: an answer on its own is propagated as before.

### 2.3 When the merge happens

- **A batch** (`propagate_many`, `dr propagate --all-approved`, 承認済みをまとめて反映): the waiting answers among the DRs of the batch are merged first, and the merged DR is propagated in their place.
- **A DR that waits** for older answers (`propagate_dr`, the order check): the waiting answers older than it are merged first, so the refusal names one DR to propagate and not twelve.
- **An answer in a project that propagates by itself** (`propagation_mode = auto`): the DR of the answer is not propagated while another open question would reach one of its documents (the documents of the open question's `impact_items`). The note says so: `DR-0007 waits for the answers to Q-0008, Q-0009 on DOC-SRS-0001; the answers go into the documents together`. When the last of them is answered, the waiting answers are merged and the merged DR is propagated once. A question with no stored reference reaches no document and holds nothing back.

`ProjectConfig.merge_answers` (default `true`) turns all of this off when `false`: every answer is its own DR again, as before this spec.

## 3. The design is read at the end of the Detail Design stage

### 3.1 The reading

With `ProjectConfig.detail_readiness` set to `true` (default `false`, so a project runs as before until the owner turns it on), the Detail Design stage reads its design for gaps once QA has passed the draft and before the documents are stored:

- the reader, its prompt (`agents/impl-readiness.md`), its checks, its gate (`readiness.checked`, three attempts) and its answer are those of spec 47 section 4;
- the design is the stored Basic Design with the Detail Design of the draft, with the item ids the draft will be stored with; the cases are the stored IT and ST cases; the decisions in force are those the implementation run would give;
- the stack conventions are those of the chosen stack (`code/stack.json`) with the time zone line, as in the implementation run. With no stack chosen yet, the reader is told that the stack's scaffold will settle the first administrator, the sign-in and its own setting names, so it reports none of them;
- the model is the QA model of the stage, and the tokens count in the stage's run.

What the gate still refuses after the third attempt is dropped with a note in the run's messages, as in spec 47; an answer that cannot be read at all is a note, and the stage goes on as before.

### 3.2 Gaps go back to the writers once

When the reading finds gaps and the team has a round and tokens left, the designer and the tester get one more cycle with one feedback line per gap: the gap, and that the Detail Design settles it (a first-account or start-data item, the error body, the setting name) unless only the Basic Design or the IT and ST cases can. QA reviews the revision as any other; a revision that escalates escalates the stage. The design is then read once more, and the second reading is the one kept. There is at most one such cycle per stage run.

### 3.3 The implementation run uses the reading

The last reading is written to `projects/<id>/design-readiness.json` with the run id and a key: the SHA-256 of the design text, the IT and ST cases as the reader sees them, the conventions and the decisions in force. When a new implementation run would read the design (spec 47 section 4), it computes the same key. When it matches, the run takes the stored reading, its gaps and manual cases, and makes no call; its messages say so. When anything differs (a document was revised, a decision was made, the stack is another), the run reads the design as before. Gaps that the Detail Design could not settle stop the run as before and go to the decision agent.

## 4. Limits

- A merged DR revises each document once for all its answers, so it is cheaper than one revision per answer only when several answers wait for the same documents; the reviser gets a longer DR text.
- The hold-back of section 2.3 counts only questions with stored references; a question about a draft item that was never stored reaches no document and is not waited for.
- The reading of section 3 is a model's reading: it will miss gaps (spec 47 section 4). Without a stack chosen before the Detail Design, the implementation run reads the design again.
- A resume of a Detail Design run that stopped during the readiness cycle reads the design again.
- Neither part has run with a real model yet. How many tokens they save is to be measured on the next real run.

## 5. Tests

- `tests/questions/test_merge.py`: waiting answers and what is not one (a lone answer, a DR of a run, a propagation begun, no document); the merged DR's text, items, approvers and extras; the merged DRs closed; confirmed facts list each answer once; `order_key` and the order check against a change DR made before and after the answers; `merge_answers` off with `merge_answers = false`.
- `tests/change/test_propagate_merge.py`: a batch of three answers and a change revises each document once for the answers, then the change; `propagate_dr` of a change that waits for answers names the merged DR.
- `tests/api/test_auto_propagation.py`: in `auto` mode an answer waits while another open question reaches its document, and the last answer propagates the merged DR once.
- `tests/pipeline/test_detail_readiness.py`: off by default (no extra call); a reading with no gap is stored with the key the implementation run computes from the stored documents; gaps go back to the designer and the tester once and the second reading is kept; with no round left the gaps are kept; gaps on unknown items go back to the reader and are dropped; the implementation run takes a reading whose key matches and reads again when it differs.

## 6. Done when

- [ ] The tests of section 5 pass, with the full suite, ruff, mypy strict and the schema export.
- [ ] `docs/architecture/11-code-map.md`, `CLAUDE.md` and the spec 13 and spec 47 notes name the change.
- [ ] A real run: answers of a project merged before a change DR and the Detail Design read at its end, with the tokens compared to the car booking run.
