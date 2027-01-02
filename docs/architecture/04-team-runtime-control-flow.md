# 4. Team runtime control flow

[Document 3](03-pipeline-data-flow.md) showed what a stage reads and writes. This document shows
**who decides what while the stage runs**. A stage is executed by a *team run* (`RUN-####`): a few
agent roles that take turns, a set of deterministic gates, and one reviewer. The runtime in `team/`
owns the loop, the counters and the record of what happened; the pipeline owns what the accepted
result is turned into.

## 4.1 Roles and who owns what

| Role | Used in | Is | Writes (single-writer rule) |
|---|---|---|---|
| `writer` | `brd`, `srs`, DR propagation | one model call that returns a draft (or a patch) | `draft` |
| `designer` | `basic`, `detail` | one model call that returns a design draft | `design-draft` |
| `tester` | `basic`, `detail` | one model call that returns test cases, exclusions and questions | `test-draft` |
| `qa` | every stage | one model call that returns issues against a checklist | `qa-report` |
| gate | every stage | ordinary code, no model | feedback messages only |

`Team.write(role, artifact, value)` raises `SingleWriterError` if a role writes an artifact it does
not own. This keeps two roles from silently overwriting each other's draft. Each artifact is stored
as a numbered file in the run's `transcripts/` folder, together with every model request and response
(`RecordingLLM`).

The writer, designer and tester may use different models, and QA a stronger one: the CLI has
`--model`, `--test-model` and `--qa-model`. A reviewer stronger than the writer is recommended.

## 4.2 The writer and QA loop (`brd`, `srs`, DR propagation)

`run_writer_review` in `team/loop.py` is the whole loop. It is generic: the caller passes in `write`,
`gate` and `review` functions, so BRD, SRS and the revision of a document in a DR all use it.

```mermaid
flowchart TD
    START([start]) --> LIM{"rounds at limit?"}
    LIM -- yes --> ESC1["escalate: max rounds reached"]
    LIM -- no --> BUD{"token budget used up?"}
    BUD -- yes --> ESC2["escalate: token budget exhausted"]
    BUD -- no --> W["round + 1<br/>writer returns a draft<br/>charge tokens"]
    W --> G{"gate finds errors?"}
    G -- yes --> FB1["post gate errors as feedback<br/>no QA call"]
    FB1 --> LIM
    G -- no --> CP1["save checkpoint<br/>draft, no feedback"]
    CP1 --> BUD2{"budget used up?"}
    BUD2 -- yes --> ESC2
    BUD2 -- no --> QA["QA reviews the draft"]
    QA --> VALID{"report usable?"}
    VALID -- "no, after 1 retry" --> ESC3["escalate: qa output invalid"]
    VALID -- yes --> BL{"blocking issues?"}
    BL -- no --> ACC([accept the draft])
    BL -- yes --> CP2["save checkpoint<br/>draft and QA feedback"]
    CP2 --> LIM
```

Points to notice:

- **Gate errors cost no QA call.** A draft that cites a line that does not exist, or leaves a
  requirement uncovered, goes straight back to the writer. A round is spent, a review is not.
- **The gate comes first because it is cheap and exact.** QA is a model, so it is slower, costs
  tokens and can be wrong. It only sees drafts that already satisfy the structural rules.
- **A round is one writer call plus its review.** The default limit is 3 rounds, set by
  `team_max_rounds` in `project.json`, or per stage with `team_max_rounds_by_stage`.
- **`team_token_budget`** is optional. When set, the run stops before the next model call once the
  sum of input and output tokens reaches it.
- **A model answer that does not fit its schema is feedback, not a crash.** An `LLMOutputError` from the writer, designer or tester becomes a gate message (`the last answer could not be used: ...`), costs one round, and its tokens are charged when the model reports them. A request that fails (timeout, connection or gateway error) escalates the run with a checkpoint, so it can be resumed; only a configuration error such as a missing key still raises.
- **Escalation returns nothing.** The loop returns `None`; the pipeline then writes only the run
  record. The escalation reasons are the stop reason followed by the last feedback, so a reader sees
  what was still unresolved.

## 4.3 The designer, tester and QA loop (`basic`, `detail`)

`run_design_test_team` in `team/design_test_loop.py` runs a **cycle** per round. The designer writes,
the tester writes against that design, and the tester may ask the designer a question before QA is
called.

```mermaid
sequenceDiagram
    participant D as designer
    participant X as gates
    participant T as tester
    participant Q as qa
    Note over D,Q: one round (cycle)
    D->>X: design draft
    X-->>D: errors (round ends) or ok
    T->>X: test draft, written against the design
    X-->>T: errors (round ends) or ok
    loop at most 2 exchanges
        T-->>D: question about a design item
        D->>X: revised design with an answer
        T->>X: revised tests (re-check every case)
    end
    Q->>Q: review the design (design checklist)
    Q->>Q: review the tests (tests checklist)
    Q-->>D: blocking design issues
    Q-->>T: blocking test issues
```

Details that matter:

- **Questions are routed in code.** The tester's `questions` become mailbox messages of type
  `question` to the designer; the designer's `answers` become `answer` messages back. At most two
  exchanges happen in a cycle (`MAX_EXCHANGES`); a further question ends the cycle and is carried
  into the next round.
- **A question about an item the designer already answered cannot be settled inside the team.**
  The information is missing, so it stops blocking, is posted to the `customer` and is reported as an
  open question of the stage.
- **When the design changes, the tester is told to re-check every case,** with the answers attached.
- **QA reviews design and tests separately,** each against its own checklist, and the blocking issues
  of each go back only to the role that wrote that artifact.
- **The design is accepted only together with its tests.** One accepted result contains both; there
  is no partially accepted design.

## 4.4 What QA does, and what the code does to its answer

QA is one stage-neutral agent (`agents/qa-reviewer.md`). The stage is chosen by the checklist file
under `skills/qa-review/checklists/`: `brd`, `srs`, `basic_design`, `detail_design`, `tests`,
`unit_tests`. Each check has an id such as `TS-05`, a severity (`blocking` or `advisory`) and a text.

The model returns only a list of issues. Everything after that is code:

```mermaid
flowchart LR
    M["model returns issues<br/>checklist_id, ref, message,<br/>action_required, customer_question"] --> V["validate_report<br/>known check ids,<br/>refs inside the draft"]
    V -- errors --> RT["one retry with the errors<br/>MAX_ATTEMPTS = 2"]
    RT --> V
    V -- ok --> CAP["cap_severity<br/>never above the<br/>checklist's severity"]
    CAP --> NORM["normalise_report<br/>actionable QA verdict"]
    NORM --> OUT["QaReview<br/>customer blocker tracked separately"]
    OUT --> WAIT{"customer_question<br/>still blocking after cap?"}
    WAIT -- yes --> PAUSE["checkpoint and wait<br/>for answer or withdrawal"]
    WAIT -- no --> LOOP["pass or repair loop"]
```

- **The verdict is computed.** `QaReport.passed` is true when no issue is blocking. The model never
  says "pass".
- **Blocking means "change this" or "ask the customer".** An issue with no concrete change in
  `action_required` is downgraded to advisory. A customer question that remains blocking after
  checklist severity is applied is also visible as advisory to the report, but is separately
  recorded as a `qa_blocker`; the run checkpoints and waits for input instead of asking the writer
  to guess. Other customer questions remain informational. Downgrades are mailbox notes.
- **Questions have a budget (spec 35).** `Team.limit_questions` keeps one record per `(checklist id, ref)`, lets at most `qa_question_budget` of them stop the run and defers the rest into the ledger. `Check.may_ask_customer = false` (the `tests` and `unit_tests` checks) turns a customer question into an ordinary issue.
- **A customer question does not end the round before the other blockers are fixed (spec 35 section 1.4).** A review with blocking customer questions and blocking issues that name a change sends the issues back as a normal round (in the Basic and Detail loop the tests review is skipped that round); the run ends `waiting_for_input` only when nothing else blocks. A waiting run records its customer questions only; QA objections become questions only when a run ends `escalated`.
- **From the second review of an artifact QA sees what changed (spec 35).** With `qa_scope = "delta"` (default) `Team.review_view` passes QA the items whose view block changed, and those of open blocking issues, in full and every other item as one `(unchanged)` line (`agents/delta.py`); the review is full when more than half changed. `Team.reviewed_lines` is in the checkpoint. The deterministic gates still read the whole draft.
- **A designer draft is repaired before it is gated (spec 36).** `BasicDesignDraft` and `DetailDesignDraft` salvage structure slips when parsed (`agents/salvage.py`: a section written as an item moves to `sections`, item-level `answers` are lifted, unknown item keys dropped). `write_design` / `write_detail` make one supplement call for SRS (Basic) or Basic Design (Detail) items the first answer left uncovered and merge the items; tokens of both calls are charged together. The `tidy_design` hook drops sections and diagrams that fail their own gate and posts a note each to the advisories, so an optional part never fails a round; depth, coverage, naming and language stay gate errors.
- **A run that is not getting closer stops early (spec 37).** `Team.stall` (`Stall` in `team/workspace.py`) escalates when one role fails its gate in three consecutive drafts without fewer errors (an unusable answer counts as one error), when three consecutive QA reviews of one artifact never have fewer blockers (the identical-set rule misses blockers that are swapped), and before a model call whose cost, priced as the role's last call, would pass `team_token_budget`. Each escalation keeps the checkpoint, so `--resume` continues.
- **Revisions are patches (spec 38).** With `revision_mode = "patch"` (default; `Team.revision_mode`) a designer or tester call that has a previous draft asks for a patch model (`BasicDesignPatch`, `DetailDesignPatch`, `TestPatch`, `UnitTestPatch`): items to `replace` by ref, to `add`, to `remove`, and optional whole lists (`null` keeps them). `agents/patch.py` applies it (replace, then remove, then add); a patch naming an unknown or repeated ref is an unusable answer with its tokens. Unchanged items stay identical, so delta review (spec 35) shows QA only the changed ones. `"full"` keeps the complete rewrite.
- **Revision requests are focused (spec 43).** In patch mode `agents/focus.py` shows the writer only what a revision is about: the designer sees the items its feedback names in full and every other item as one `(unchanged)` line (sections cut, diagram sources left out); the tester sees the design items that changed since its previous draft (remembered by `pipeline/stage.LastSeen`, lost on resume) and those named in the feedback, the cases that verify them and those named in the feedback, the rest indexed. When nothing or more than half would be shown, the full view is sent.
- **Late blockers that matter stay blocking (spec 39).** `Team.settle` still downgrades a blocking issue that is new after the first review of an artifact, unless its item changed since the previous review (`Team.changed_refs`, filled by `review_view`; Basic and Detail only) or its check has `keeps_blocking = true` (coverage, contradiction and fidelity checks, and every `*-KB` check; `Team.keeps_blocking` is set from the stage's checklists). At most `LATE_BLOCKER_CAP` (5) such issues stay blocking per review.
- **Facts the upstream leaves open are not defects.** The QA prompt (rule 6) and the `tests`
  checklist (TS-02, TS-05) tell the reviewer not to demand a case, a check or an exclusion for a
  detail the upstream material does not state, such as the event a deadline is counted from.
- **Advisory issues never block.** They are collected in `advisory_issues` and shown in the result.
- **Only the first review of an artifact may raise new blocking issues.** `Team.settle` keeps a later blocking issue blocking only if the same (checklist id, item reference) was blocking before; any other becomes advisory with a note. Without this a reviewer that samples a different part of the draft each time never runs out of new points (dry-run 5: 56 issues in 7 rounds). The pairs are saved in the checkpoint, so a resumed run does not get a second first review.

## 4.5 The run workspace

`Team` is the state of one run, kept in memory and written to `runs/RUN-####/`:

| File | Content | Committed |
|---|---|---|
| `team-summary.json` | status (`done`, `escalated`, `waiting_for_input`), rounds, issues raised and resolved, tokens and budget, escalations, customer questions, resume count | yes, at the end |
| `team-tasks.json` | the task list: `T-01...`, title, owner, status (todo, in progress, blocked, done), dependencies | yes, at the end |
| `mailbox.json` | messages: sender, recipient, type (`question`, `answer`, `feedback`, `done`), item reference, round, body | yes, at the end |
| `transcripts/NNN-round-R-<name>.txt` | every model request and response and every artifact | no (gitignored) |
| `checkpoint.json` | the last validated drafts, pending feedback, upstream versions, counters | no (gitignored) |

Summary, tasks and mailbox are committed once, by `finish`, with status `done`, `escalated` or
`waiting_for_input`. A run cannot finish as `done` while a task of that attempt is not done; stopped
runs mark unfinished tasks `blocked`.

Each task depends on the one before it, so the task list reads as the order of work: draft, review,
revise, review. The mailbox is the readable story of a run: each gate error, QA issue, question and
answer in order.

## 4.6 Stops and escalation

A run escalates when it cannot produce an accepted result. The reasons it records:

| Reason | When |
|---|---|
| `max rounds reached (N)` | the round limit was hit with blocking issues or gate errors still open |
| `token budget exhausted (used/budget)` | the optional token budget was reached |
| `waiting for customer input: ...` | a QA blocker needs an answer or withdrawal; the run is `waiting_for_input` |
| `no progress: ...` | the same non-empty QA blocker set remained after a targeted repair |
| `qa output invalid: ...` | QA's report was unusable twice |
| `model request failed in <role>: ...` | a writer, designer, tester or QA request timed out or failed (`MASTERBA_REQUEST_TIMEOUT`, `MASTERBA_MAX_TOKENS` set the limits); a rate limit or an outage (429, 5xx, a lost connection; spec 51) is first retried up to `MASTERBA_RATE_LIMIT_RETRIES` times with the wait the endpoint asks for, at most 300 s (spec 40) |
| the last feedback | appended to every reason list, so the open problems are visible |

On escalation or while waiting, the pipeline stores no requirement, document, link or workbook.
What remains is the run record, the transcripts and the checkpoint. The next step is the owner's:
answer or withdraw blocker questions, resume the run, raise a clarification Decision Record from it,
or change the inputs.

## 4.7 Resume

A checkpoint is written after the gate passes (in the design loops as soon as the design passes its gate, before the tests are written, spec 51) and again after a QA review that blocks, so a resumed
run starts from the last good draft **and** the feedback that was pending, not from nothing.

```mermaid
flowchart LR
    ESC["RUN-0003 stopped<br/>checkpoint.json kept"] --> CMD["resume RUN-0003"]
    CMD --> CHK{"run exists, stage matches,<br/>stopped status,<br/>checkpoint present?"}
    CHK -- no --> ERR["ResumeError"]
    CHK -- yes --> UP{"upstream versions<br/>unchanged?"}
    UP -- no --> ERR2["ResumeError:<br/>inputs changed,<br/>start a new run"]
    UP -- yes --> RO["Team.reopen<br/>same run id, counters restored,<br/>limit = rounds used + 3"]
    RO --> LOOP["continue from the checkpoint's<br/>drafts and feedback"]
    LOOP --> FIN["finish: commit<br/>RUN-0003 done (resumed)<br/>or escalated (resumed)"]
```

Rules of a resume:

- An **escalated** or **waiting_for_input** run of the **same stage** resumes, and only if the inputs have the same
  versions as when it ran (`upstream` in the checkpoint, for example `{"DOC-SRS-0001": 1}`; for the
  BRD, the intake file name). If the SRS changed, the old drafts no longer fit.
- `--rounds N` adds N rounds to what the run has already used; dashboard resume defaults to one
  additional round, while other callers may request more.
- Tokens, issue counts and the task list carry over. The earlier attempt's open tasks stay
  `blocked`, and the `done` check covers only the new attempt.
- The summary is rewritten and committed again, with ` (resumed)` at the end of the subject.
- The checkpoint is local to the machine: it is gitignored on purpose, so drafts that were never
  accepted do not enter the project history.

## 4.8 Questions and confirmed facts

The loops collect what only the customer can settle and give back what the customer decided ([document 7](07-customer-questions.md)). `Team` keeps question drafts by source (the writer's open questions, QA's `customer_question` issues, the tester's unresolved questions) and QA's latest blocking issues. After `finish`, `stage_result` records them in the ledger; stopped runs also record at most 10 blocking objections. Every model call carries confirmed facts as a `<confirmed>` block. New projects default to 100,000 tokens per run; usage and budget are stored in the run summary and usage carries over on resume.

## 4.8a The implementation loop (`impl`, spec 44)

`pipeline/impl.py` `run_impl` opens a `Team` with stage `CODE` and its own budget
(`impl_token_budget`) and runs `team/impl_loop.py`:

Before every model call the run reads `project.json` again (spec 55): a changed budget applies at once,
and the optional limits per slice (`impl_slice_token_limit`), for the average of the last slices
(`impl_slice_average_limit`, checked after a green slice) and for the system step
(`impl_system_token_limit`) stop the run as a budget stop. `masterba run stop` asks the run to stop
before its next slice, or before the next fix or review of the system step.

Before the run is opened, a **preflight** sends one small request to every model and checks the sandbox,
so an unreachable one costs nothing (spec 47 section 3).

0. **Design readiness** (`design-reader`, strong tier, spec 47 section 4) reads the design and the IT and ST
   cases once for gaps: who creates the first account, where start data comes from, undefined errors, unnamed
   settings, decisions a document contradicts. The gaps are settled together in one Decision Record. Cases
   the sandbox cannot run (days of uptime, backup and restore, load) become **manual**.
1. **Architect** (strong tier) reads the approved Basic and Detail Design and the test cases and
   returns contexts, elements and slices with keys and positions. Code assigns the ids and runs the
   gate (`impl/architecture.py`): every module, processing step and API item in exactly one slice or
   left out with a reason, every UT and IT case in exactly one slice, ST cases in none, a repository
   per aggregate, only approved references. Three attempts, then escalation with nothing written.
2. On a pass: `code/stack.json`, `domain-model.json`, `domain-model.md` and the scaffold copied
   into `code/workspace/` with one package per context are committed (`code(P): domain model ...`).
3. **Per slice**, in plan order: the test writer (standard tier) writes test files only; code checks
   that every case of the slice is named, then the sandbox runs `test_unit` and the red check
   (`red_problems`) sends back a test that already passes or does not parse. The coder (standard
   tier) writes non-test files only; `typecheck`, `lint` and `test_unit` run until every UT case of
   this and earlier slices passes, then the **code gates** (`impl/code_gates.py`: layers,
   dependencies, `@trace` headers, tests untouched, secrets, no route or role code the documents do not name, the UI kit rules, then the `coverage` step for the
   touched `domain` and `application` files; size is advisory). A gate failure is one more coder
   attempt with the problems as feedback. Up to `impl_max_attempts` each; from the third attempt
   the role uses the strong tier (the coder only when its last failure differs from the one
   before, spec 72, `impl_upgrade_on_change`). The coder may change part of a file with `edits`
   (spec 72, `impl/edits.py`, `impl_code_edits`): code makes them whole files before any check,
   and an edit that does not apply writes nothing. The coder may put `questions` in its answer: the test writer
   answers through the mailbox (a note, and test files it corrects; at most 2 per slice).
4. **Review** (strong tier, `impl/review.py`): the reviewer reads the slice without file contents,
   the gate advisories and the slice's unified diff, against `impl-ddd.toml` and
   `impl-security.toml`. Code normalises the issues (caps severities; a blocker needs an action and
   a non-test file) and settles later rounds (spec 39 on files: a kept blocker, or at most 5 new
   ones on changed files or `keeps_blocking` checks). Blockers go back to the coder, then green,
   gates and review run again. The same blocker set twice, counts that never go down over three
   reviews, blockers after the 3rd review, or three gate failures in a row without fewer problems
   stop the run; so does a call whose last cost would overrun the budget. A reviewed slice is
   committed (`code(P): checkpoint RUN-#### SL-##`) and the checkpoint records it, so `--resume`
   continues after it.
   A slice's brief shows its contexts' backend and frontend folders (`frontend/src/<context>/`),
   the frontend root files and the API client, so a screen slice writes its React component and
   its Vitest test in the same red/green loop.
   **Fixes are carried** (spec 67): what the code gates and the review stopped a finished slice
   for is noted by key (`impl/carry.py`), and the briefs of the test writer and the coder of the
   later slices list at most `impl_carry_notes` (5) of them; the run report counts per slice the
   notes shown (`carried`) and those that came back (`repeated`).
   **Lessons** (specs 68 and 69): lessons a person approved from the ledger of all runs
   (`masterba lessons`) end the system prompt of the writers, designers and testers of their
   stage, and the stack conventions of the coder (`lessons/prompt.py`).
   **IT and ST run early** (spec 47 section 5): the slices of the first path (sign-in and one screen) come
   first, followed by a smoke case; after that each IT or ST case runs as soon as the slices it needs are
   done. A case that waits for data of a later slice is put off to that slice.
   The light-tier **file scout** picks the files a brief shows, before the brief is paid for.
5. **System step** (`team/impl_system.py`, once per run, `system_done` in the checkpoint): the
   end-to-end writer (standard tier) writes Playwright tests in `e2e/tests/` for every ST case that has
   none yet (skipped when the stack option `frontend` is `none`); then the sandbox runs `test_it` and
   `test_st` on an internal network with a throwaway PostgreSQL, ST against the started backend
   and Vite server. Failing IT or ST cases go to the coder with a system brief; each fix must keep
   the unit tests green and pass the code gates before IT and ST run again (same attempt cap and
   upgrade rule). The coder's questions on ST tests go to the end-to-end writer. A final review and a sweep of who may
   call what close the step. A green system
   step first lets the sandbox write the database migration (step `migration`, no model call;
   `team/impl_migration.py`, spec 50 section 3), then commits `code(P): system tests RUN-####`.
6. After the system step code scans the workspace (trace headers, test case ids), assigns
   `CODE-####` ids into `code/index.json`, writes the run's report `code/reports/RUN-####.json`
   (results per case and level, coverage per layer and context, slice stats, tokens per role and
   model, RTM rows) from what the loop recorded, and commits `code(P): implement RUN-#### (...)`.
   Then each test specification with recorded cases gets a new version with `last_result`,
   `run_id` and `run_at` (a `result_only` change), rendered when the CLI runs the stage.

**When the team cannot go on** (spec 45). `run_impl_autonomously` wraps the run. When it escalates on a gap
in the design, the decision agent (strong tier) proposes a `design_gap` DR; code refuses one that loosens
access, money, personal data or working-hours rules or removes a requirement, screen or test case, and
allows at most `autonomous_dr_limit` (10) per run. The DR is propagated and the affected slices run again. A
slice that stalls without a gap is split once by the architect. A run that still stops names one reason and
what a person can do: `budget`, `unreachable`, `credential`, `safety_limit` or `no_progress`. `masterba
impl-check` runs every check on the code as it is, without a model call.

**Applying a Decision Record** (`run_impl(from_dr=...)`, spec 44 section 10.1): `plan_dr` compares
the documents with the versions in `code/baseline.json`, maps the changed items onto
`code/slice-plan.json` and names the affected slices. The new run (trigger = the DR id) loads the
domain model instead of calling the architect, treats every other slice as done, and runs the
affected ones through the same loop with two differences: only changed UT cases must be red (no
changed case: no test writer call), and the briefs carry a "What changed" block. The system step,
the index, the report and the baseline then run as above.

Feedback between the roles and the sandbox goes through the mailbox; every request, answer and
runner output goes to the run's transcripts (masked, spec 30).

## 4.9 Why it is built this way

| Decision | Reason |
|---|---|
| Gates in code, before QA | structural rules (coverage, references, quotes) are exact; checking them with a model is slower and unreliable |
| QA issues must name an action | a blocking issue with no possible fix makes a run loop until the round limit |
| Verdict computed, never asked | a model asked for a verdict can contradict its own issue list |
| IDs assigned after acceptance | the writer cannot reuse, skip or renumber an ID, and a rejected draft never consumes one |
| Drafts and transcripts kept off git | git history stays a record of accepted business actions only |
| Same loop for BRD, SRS and DR revision | one tested loop; the stage supplies only `write`, `gate` and `review` |
