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
| C7 | Every call sends the files again in full: the slice, everything it builds on (transitively), conventions, the file list. A retry sends the same brief once more. | `slice_brief`, `_dependency_files`, `system_brief`; no prompt cache is used |
| C8 | Nobody can see where the tokens went. Only a total is kept, and most stops say "still not green" without a cause. | no ledger per call; the reasons of `_Stop` |

Sections 10.2 to 10.49 fixed single symptoms. C1 to C8 are the way the work is done, so they are changed here.

### 1.1 Measured on RUN-0025

Read from the run's summary, checkpoints and 1712 transcripts (no model call). The gateway reports no output tokens, so the totals are input only. Sizes are characters of the requests.

| Stage | Tokens | Share |
|---|---|---|
| Slices written the first time (rounds 1 to 39) | 11.37 M | 48% |
| System step, first time (rounds 40 to 55) | 7.93 M | 33% |
| Slices built again after DR-0137 (rounds 56 to 69) | 4.13 M | 17% |
| System step, second time (rounds 70 and 71) | 0.48 M | 2% |

| Role | Calls | Share of input characters | Mean request |
|---|---|---|---|
| Coder | 221 | 53% | 165,000 |
| Test writer (with answers) | 156 | 35% | 153,000 |
| End-to-end writer | 27 | 7% | 179,000 |
| Reviewer | 53 | 5% | 67,000 |

The run was resumed 40 times; all of IT and all of ST ran 60 times each. The first system step stopped 8 times with almost the same list of failing cases: C4 alone let most of its 7.93 M pass without a gain. About 25 stops have no cause on record (C8).

## 2. Order of a run after this spec

1. **Preflight** (section 3): models answer, sandbox answers. No token of the run is spent before.
2. **Design readiness** (section 4): one review of the design; gaps are settled together, before the architect.
3. **Slices with early IT and ST** (section 5): the sign-in slice first, and each case runs as soon as the slices it needs are done.
4. **System step** (section 6): only what is still failing, by cause, with a stop on no gain.

## 3. Preflight and a check without a model (PR 47.1)

- `run impl` sends one small forced-tool request to every distinct model of the tiers before it opens or resumes the run. A model that does not answer stops the command with the reason `unreachable` and the name of the model; no run is opened and no checkpoint is touched. The probe has its own deadline of 60 seconds.
- `masterba impl-check --project PRJ-###` runs the type check, lint, unit tests, code gates, IT and ST on the workspace as it is, **with no model call**. It prints the results per level and the failures grouped by cause (section 6.1). The code gates compare the workspace with the scaffold of the stack, so every file the team wrote is checked. It writes nothing to the project.
- **Ledger.** Every model call writes one line to `runs/RUN-####/calls.jsonl`: stage, slice, role, model, attempt, characters sent, tokens in and out as reported, seconds, and the result of the answer (accepted, gate failed, unreadable). The report sums it by stage, role and slice.
- One line of the ledger is written when the answer arrives and its result is corrected when a gate or a test step refuses that answer. The propagation of a Decision Record is a run of its own and keeps its own token count; its tokens are added to the run that made the Decision Record (section 4). The ledger stays local like the transcripts; the report carries its sums.
- **Cause of a stop.** Every stop names one class: test, code, design, environment, model or harness limit, with the evidence it was read from; `unknown` is allowed and counted. Every stop, also one after which the run is resumed, adds a line to `runs/RUN-####/stops.jsonl`, and the report counts the classes. A slice or a system step that only used up its attempts is `unknown`: the text of the stop does not say what is wrong.
- Working rule: after a change of the harness, `impl-check` on the stopped workspace comes first. A paid resume starts only when the check shows that the cause of the last stop is gone, or that only a model can remove it.

## 4. Design readiness (PR 47.2)

Before the architect of a new run, and before the first resume of a run that has no readiness result, one call of the strong tier reads the Basic Design, the Detail Design and the IT and ST cases against a fixed checklist:

1. The first account of every role: who creates it, from what, and whether that needs data only another role can create (a circle is a gap).
2. For every kind of data the ST cases start from: an API or a seed that creates it, and a role that may call it.
3. Every error the test cases expect: status and body are defined.
4. Every environment value a test needs is named.
5. Cases that cannot be automated in the sandbox (uptime over days, backup and restore, load beyond the sandbox) are listed as **manual**.
6. No design item and no IT or ST case says the opposite of a decision in force (added by spec 49 section 2.2, which says how it is settled).

The answer (`agents/impl-readiness.md`, role `design-reader`, strong tier) is a list of gaps, each with its check and the design items it concerns, and a list of manual cases. Code checks that the items and cases exist; an answer with unknown ones goes back, and what is still unknown after the last attempt is dropped with a note in the run's messages.

The reader also gets the conventions of the chosen stack. What the stack fixes (the names of the environment values of the scaffold, the first administrator) is no gap: a design document does not repeat it.

**Where it runs.** Inside the run, after it is opened and before the architect, so its tokens are in the budget and in the ledger (stage `readiness`). The result is kept in the checkpoint; the review is not repeated on a resume. A run started for a Decision Record on finished code does not repeat it either: it takes the manual cases from the last report.

Spec 63 section 3: with `detail_readiness`, the same reading runs at the end of the Detail Design stage and its gaps go back to the writers there; a run whose reading would be the same (same design, IT and ST cases, conventions and decisions) takes that reading and makes no call.

**Data from before a change is a manual kind too** (`earlier_data`, added 2026-12-26). Finding of the car booking project (RUN-0034): a Decision Record adds the number of passengers to a booking, and the system test TC-ST-0036 checks that bookings registered before the introduction keep it empty. Every system test starts on an empty database, the application refuses a booking without the number, and a test may not write to the database. The end-to-end writer said exactly this and wrote no test; the harness answered "TC-ST-0036 has no test named after it" (70,000 tokens) and would have asked until the run stopped.

- Only an ST case can be of this kind: an integration test can insert the old row itself. Code checks that the text of the case speaks of data from before the introduction, a migration or a release; the word of a model is not enough.
- The design reader may name it, and so may the **end-to-end writer** (`manual` in its answer: case id to reason), because a run for a Decision Record has no design review. What code refuses goes back to the writer with the reason.
- The case then counts as every manual case: no test is asked for, the reason is in the report and in the test specification, the checkpoint keeps it.

**Gaps.** A run with gaps stops with one reason per gap (`design readiness: design gap: ...`, class `design`). The decision agent then settles them **in one decision step**: it answers every gap, and code applies the fail-closed checks of spec 45 to each answer.

- An answer "this is no gap" drops that gap: the second reading wins.
- When every other answer may stand, they become **one DR**, propagated once. It counts as one decision for `autonomous_dr_limit`.
- When one answer may not stand, no DR is made and the run stays stopped with that gap as its known gap, before any code is paid for. A plain resume asks the decision agent again; a person can settle the gap with a Decision Record of their own and start a new run.

**What a DR costs.** The calls of the decision agent and of the propagation are written to the ledger of the run that stopped (stage `decision`) and added to its tokens, so `impl_token_budget` covers them. Each revised document keeps its own limit, `team_token_budget`.

**A propagation that stops half way** leaves the DR approved. The known gap then names the document run that stopped and why. A resume does not ask for a second decision: it finishes that DR first (the documents already revised are kept) and then goes on.

After the DR the same run goes on: with the new document versions and the architect when it has no plan yet, otherwise as any DR applied to a stopped run.

**When every slice is already built**, the review comes too late to save anything: the code has made a choice where the design is silent, and the tests judge it. Its gaps are then only written to the run's messages, no decision is asked for them, and its manual cases are used. A gap that makes tests fail still stops the system step with its own reason and gets a decision of its own, which touches only what it concerns. A run with some slices still to build settles all gaps as above. Finding of RUN-0025 on a copy (2026-12-24): resumed with 20 slices built and one known gap behind 36 failing ST cases, the review found 12 gaps, their one DR changed 28 Detail Design items and 76 unit cases, cost 1.5 million tokens to propagate, and marked 20 of 21 slices to be done again.

**A DR that was taken back.** The checkpoint of a run is not in git. When the work tree is put back to a commit from before a DR that the run had started to apply, the checkpoint still names that DR. A resume sees that the project has no such Decision Record, drops the change, counts the slices it had marked for redo as built again (the code went back with the tree), leaves out the items and cases of the plan that no longer exist, and takes the document versions as they are. The tokens spent stay counted. No one edits run state by hand.

**Manual cases** are not given to the architect, the test writer or the e2e writer, are not run, and are not failures. A test that an earlier harness wrote for one is left out of the IT and ST steps. The run report shows them as 手動 with the reason, in the counts per level too, and the test specification keeps `last_result = manual` with `manual_reason`. The workbook of the test specification does not change: its 判定 column is filled in by the people who run the case.

A case is manual only when it matches item 5: the answer names one of three kinds (`long_period`, `backup_restore`, `load`), and code looks for the words of that kind in the text of the case itself. A case whose text does not speak of it is refused, so this is no way to hide a failure. Unit cases are never manual.

## 5. Early IT and ST (PR 47.3)

### 5.1 The first path comes first

The architect names the **first path** (`first_path`): the slices for sign-in, the accounts of the roles and one screen that shows data, as few as possible. Code then orders the plan: the slices of the path with everything they depend on come first, the others keep their order. When the architect names no path, or none of its slices has a screen, code adds the first slice that has one. Nothing is sent back to the architect for this, so it costs no call. A plan without a screen (no frontend) has no first path.

The path is kept in the slice plan. A plan from before this PR has none and runs as before.

### 5.2 IT cases when their slices are done

An IT case is **ready** when every slice that owns something it verifies is done. When the unit tests and the gates of a slice pass, the IT cases that became ready with it are run, only those, before the review. A failure goes to the coder with the brief of this slice, at most twice; the unit tests and the gates must pass again each time. Changes that the review asks for are followed by one more run of the same cases.

A case that still fails is left to the system step and named in the advisories of the slice. It does not stop the run: other slices do not depend on it, and the system step works by cause.

**What a stop keeps.** When a slice is green (unit tests and gates) and the run then stops for the token budget, an unreachable model or an interrupt, during its early cases or its review, the workspace goes back to the last green state of the slice, which is committed and named in the checkpoint. A resume goes on with the early cases of that slice; its tests and code are not paid for again. Any other stop drops the slice as before. Finding of RUN-0025 on a copy (2026-12-24): SL-21 was green twice and lost twice, 491,000 and 210,000 tokens.

What the early cases and the review add is kept in the same way: the end-to-end tests written for the slice, and each correction for the reviewer that came back green. RUN-0005 (2026-12-26) was stopped after four ST cases of SL-14 had passed and a blocker of the review was repaired; both went back to the state before.

**The early cases have questions of their own.** The limit of two questions per slice counts from the start of the early cases again. The coder of SL-14 had asked its two while it wrote the slice. Then TC-IT-0011 failed because the test signed in with the wrong account; the coder said so twice and was told that no more questions are read, so nobody corrected the test (141,000 tokens for two answers without a change).

### 5.3 The smoke case

When the slices of the first path are done, the e2e writer writes the shared helpers and one **smoke case**: sign in with every role the application has an account for, and create the start data the ST cases need, as far as the application can do it already. It has the reserved id `TC-ST-0000`, which no test specification uses, so it is run and read like any other case. It is in no count of the report.

The run does not go on while the smoke case fails. The e2e writer looks first, because a test can be wrong; then the coder changes the code. After three rounds the run stops:

- with a **design gap** when the last message is a refusal of permission, so the decision agent settles it and the run goes on;
- otherwise with `no progress` on the first path.

The change of the last round is undone, the tests stay. A resume runs the smoke case again before any other slice.

Findings of RUN-0025 on a copy (2026-12-25), the first full ST after its DR: 1 of 44 passed, as before the DR. The helper of the e2e tests created departments and employees with the administrator, who has no right to; the DR had added the HR account that does it, and nobody told the e2e writer. The plan was older than this section, so it had no first path and no smoke case. Rules:

- **Every plan with a screen has a first path.** A plan that names none (made before this section) gets one when the run opens it: the first slice with a screen and what it builds on, ids and order unchanged.
- **A DR closes the path again.** When the last slice that a DR runs again is done, the smoke case runs once more: a DR can change an account or the start data. A smoke case that still passes costs no model call.
- **The helper is corrected, not doubled.** The brief of the smoke case shows in full the files that read an account from the environment, so the writer sees the login id and the role each one gets, and tells the writer to correct an existing helper that uses an account whose role the route does not name.
- When every slice is built already, the first path runs only the smoke case; the ST cases go to the system step, which works by cause.

### 5.4 ST cases when their slices are done

After the smoke case, an ST case is written and run as soon as it is ready, by the rule of 5.2. The writer gets only these cases, the helpers and the screens of the slices they verify. A failure goes to the e2e writer first and then to the coder, at most twice each, and is then left to the system step (section 6.18).

### 5.5 An IT case has an integration test

An IT case counts as tested only by a file the integration step runs. A unit test of a screen with a fake API client that carries the id of an IT case does not prove the integration, and the IT step never reports the case. Finding of RUN-0025 (2026-12-25): two such cases of older slices became ready with a later one; no test ran for them, the coder was asked twice to make them pass (226,000 tokens), and it could not.

- The test writer's answer is sent back when an IT case is named only outside the integration tests.
- An IT case with no integration test, met in an early run or in the system step, goes to the test writer of its slice, once, and never to the coder. When it still has none, an early run leaves it to the system step with an advisory.

The system step writes the ST cases that no slice made ready, runs everything, and fixes what is left and what regressed.

The calls that these runs cause are in the ledger under the stage `early`.

### 5.6 An ST case waits for the slice that builds its data

Finding of the car booking project (RUN-0005, 2026-12-26). SL-10 builds the search for free vehicles. Its case TC-ST-0010 verifies only that search, so it was ready by the rule of 5.2; its precondition is "V2 is reserved", and SL-14 builds the reservation. The e2e writer said so in its first answer, wrote a test that fails on purpose, because every case must have one, and the harness paid for fixes: 11 calls and 520,812 tokens in the early step of one slice, part of them on two real faults. The coder asked twice to put the case off. Both questions went to the test writer, which agreed and changed the end-to-end test; that change was refused, because end-to-end tests are not its files. By the preconditions in the test specification, at least seven more cases of the same plan would have met the same.

Trace links say what a case verifies, not what data it needs. The role that writes the test reads both, so it decides, and code checks the answer:

- The brief of an early ST case lists the slices that are not built yet. A case that needs data or a function only one of them builds is returned in `later`, with the id of the last slice it needs, and gets no test now. An id that is not in the list is sent back.
- Such a case is not run and nobody is asked to fix it. When the slice it waits for is green, the case is written and run with the cases of that slice. A case whose slice is split or never comes is left to the system step, which writes every case without a test.
- The e2e writer may also put a case off when it is shown the failure. The test it has is then run when the slice is there, and corrected like any other when it fails.
- **A question of the coder about an ST case goes to the e2e writer**, in the early step as in the system step.
- The smoke case and the system step know no `later`: every ST case has a test that ran, or its failure is in the report.
- The cases that wait are kept in the checkpoint. A case whose slice is being worked on waits until the early step of that slice has ended: a stop in between does not lose it (TC-ST-0028 of RUN-0005 was forgotten by the resume after SL-15 was stopped, and was left to the system step without a word).

**A finding of the reviewer can wait too.** SL-13 of the same run builds the operation history; the design says that every operation on a booking writes one. The operations are built by SL-14 to SL-17. The reviewer blocked the slice twice because nothing calls the recorder, the coder could not write the call, and the run ended with "no progress" after 283,000 tokens (slice and decision agent).

- The brief of a slice review lists the slices that are not built yet. A blocking issue may name one of them in `later` when only that slice can write the missing code. It does not block; it is handed over.
- The slice it names shows it to the test writer, the coder and the reviewer, who checks it like an entry of its checklist.
- Code hands over only to a slice that is still to be built, and never an entry of the security checklist: what is unsafe now is repaired now. Any other `later` is ignored and the issue blocks.
- A finding whose slice was split is shown to every slice built after that. The findings are kept in the checkpoint.

**A stopped process is an interrupt.** `masterba run impl` treats SIGTERM like Ctrl-C, so what 5.2 keeps is kept: the same run was stopped by SIGTERM and lost a green slice of 202,633 tokens.

## 6. The system step spends by cause (PR 47.4)

### 6.1 Causes

Failing cases are grouped by a signature: the level, the step that failed (setup or the case itself) and the message without ids, numbers, dates and quoted values; HTTP status codes stay, because 403 and 500 are different causes. The coder gets one cause, with the cases it explains, instead of a group of cases: three of them in full, the others by their id. The cause tried the fewest times comes first, then the one with the most cases.

### 6.2 Run the few, then the many

The sandbox takes an optional list of test case ids. After a fix, one or two cases of the cause run first. When they still fail for the same cause, the fix did not help and nothing else runs. Otherwise all IT and ST run, so the check for regressions stays; a case that now fails for another reason also leads there, because a case run alone can miss data that an earlier case makes. A fix that breaks a passing case goes back to the state of the last full run.

### 6.3 Stop on no gain

- The step keeps the workspace with the most passing cases. A stop restores that state, never a worse one.
- Only a state that IT and ST ran on counts. A change that a stop left unproven is not kept.
- Two fixes in a row that reached the tests without a higher count of passing cases end the step with the causes that are left. A fix that a gate refused before the tests is limited by the number of attempts, and so is a fix while the system does not start at all. The count is kept in the checkpoint, so a resume does not start it again unless the design, the harness version or the models changed.
- The report shows tokens per stage (readiness, slices, slices re-run for a DR, early runs, system) and per cause.

### 6.4 Smaller briefs (PR 47.6)

Slices written the first time are the largest part of the cost, and their cost is the size of the brief times the number of attempts.

An answer of the coder replaces whole files. A file is therefore in one of three states in a brief: **in full** (it can be changed), as its **public surface** (it can be called), or only **named** in the list of files (it can be asked for).

- The public surface of a file is its exported names with their signatures, types and decorators, and its constructors, without function bodies and private members. It is read from the text by code, not by a model. A file whose surface cannot be read safely is shown in full, never as a guess.
- In full for the coder: the files an error, a gate or a reviewer names and the files that declare a type they name; the files this slice changed; its test files; the existing files that carry a trace header of its design items or domain elements, or that its tests import; and the wiring files of the application and of its contexts (module, `App`, API client). For the test writer: the test files of the slice only.
- As surface: what the files in full import, the other files of the slice's contexts, and the files of the slices it builds on **directly**. Slices further back are named only.
- The files in full and the surfaces each have a budget in characters. The files an error names or the role asked for come before the budget (up to the limit of section 6.14), but they use the budget of the files in full, so a brief with many named files adds little else. A file meant to be shown in full that does not fit is named with the words "ask for it"; a surface that does not fit is only in the list of files.
- The workspace files are listed by folder, not one path per line.
- Decisions in force are ranked by how close they are to the slice: those that name one of its design items or test cases, then those that name an item these come from (one link away before two), then those that name no item. They are shown in that order, the newest first, up to a budget of 6,000 characters. A decision that names only other items is left out; the ones left out are counted in one line. A propagated decision is already in the documents, so the block only settles what a document still says differently. The system step ranks them the same way for the slices it works on.
- **A retry** sends the slice, its design lines and test cases, the files in full and the errors, with the surfaces of only what those files import. A call has no memory of the last one, so the design and the cases stay; the surfaces of everything around the slice do not. Both budgets are half of those of a first call: what the error does not name can be asked for.
- **Ask for a file.** The coder and the test writer may name files in `needs` instead of answering, once per attempt; the same call is then made again with these files in full, as many as fit in 60,000 characters, and with the words that the answer is due now. The files that did not fit are named. An answer that asks again and writes nothing is asked for one last time; if it still has no file, the attempt fails with that reason and no test runs, because the code has not changed. An answer that rewrites an existing file which was not shown in full is not applied: it counts as this question. The files a role asked for stay in its briefs for the rest of the slice, a new question first when the budget is short. Finding of RUN-0025 on a copy (2026-12-24): each attempt forgot them, so SL-18 paid 190,000 of its 519,000 tokens for four questions, two of them asked by a role that had asked before. This keeps a small brief from turning into invented signatures (spec 44 10.5) or into a file that loses what the coder could not see.
- **A changed case is corrected where it is.** When a slice is done again for a DR, the brief of the test writer names the test files that already hold a changed case. An answer that leaves such a file as it was and tests the case elsewhere is sent back once with the names of these files; if the writer leaves it again, its answer stands. Finding of RUN-0025 on a copy (2026-12-24): the case of the service hours got a new file, the two old files with the old rule stayed, and the early run failed on them. These files are shown in full whatever the budget of the brief, because the writer has to rewrite them; shown as a surface they cost a call only to ask for them.
- **Files to create.** The files the slice's tests import and that do not exist yet are listed for the coder with their exact path and the names they must export; code reads this from the tests. An answer that still leaves one of them out is sent back before the sandbox runs, unless it asks a question about the test. The other files of the context such a file belongs to (`identity` of the scaffold too, which no domain model names) are shown as surface. A file outside the project folders of the stack (`src/App.ts` beside `frontend/`) is refused with the folders that exist.
- **Prompt cache.** The stable part of a request (prompt, review rules, conventions) comes first, then what stays the same over the attempts of one slice (slice, design, test cases), then the files and the errors. The ends of both stable parts are marked for the cache. `MASTERBA_PROMPT_CACHE=off` leaves the marks out for a gateway that refuses them. Whether a gateway honours them is read from the ledger, which keeps the input tokens read from the cache; the token budget counts them in full.
- The system step follows the same rules: the files an error names and the failing tests in full, then the production files of the owner slices up to the budget, everything else as surface, the API counterparts first (their routes and types are in the surface). The frontend is left out of the brief of a cause with only IT cases.

The limit of a brief is `impl_brief_limit` of the project (characters, default 100,000; the requests of the coder and the test writer). A request over it is still sent, because a missing file costs more than a long brief, and the ledger marks it.

### 6.5 The files are picked before the brief is paid for

Asking for files is right, and it is dear: the whole brief is paid once to learn which files are missing, and once more with them. In the redo of SL-21 of RUN-0025 (2026-12-24) five of eleven calls only asked, 268,000 of 629,000 tokens. Every file asked for was in the list of files, and what decided the choice was the error, the changed cases and that list, not the rest of the brief.

A **file scout** (role `file-scout`, light tier, `agents/impl-file-scout.md`, tool `submit_file_picks`) therefore reads only these: the slice and its cases in one line each, what changed, the error, the list of files, and which files the brief shows in full anyway. It names at most 12 files; the role then gets them in full, as if it had asked for them, and may still ask.

- It is called where the brief is known to miss files: the first call of the test writer and of the coder in a slice done again for a DR, a fix after a failing IT or ST case of a slice, and a fix of the system step. Since section 6.16 also the first call of both in a new slice that builds on another one.
- Code keeps only names that exist and are not shown already, within the budget of asked files. An unreadable answer or an empty one changes nothing.
- The picked files stay in the briefs of that role for the slice, like asked ones; in the system step they hold for that attempt.
- The ledger has the role, so its cost and the number of calls that still ask are read from a run. When it does not lower the tokens per finished slice, it is removed.

### 6.6 A fix starts from what the test saw

Finding of RUN-0025 on a copy (2026-12-25), 20 of 45 ST cases passing: three fixes cost 1.1 million tokens and brought two cases. Four of the five calls of the e2e writer only asked for files that nobody gave it, and the coder wrote "the report does not say which step or locator timed out". Playwright's JUnit report has a short `message` ("expect(locator).toBeVisible() failed") and the rest in the body of the element: the locator, the expected value, the line of the test. The sandbox kept only the attribute. So ten failures with ten different locators were one "cause", and both roles worked blind. Most of the remaining failures were faults of the tests, each fixed or not fixed one group at a time.

- **The whole failure is read.** Beside the message, a case result has a `detail` (locator, expected and received, the first lines of the call log, the failing line of the test, where it was called from) and, for ST, `page`: the text snapshot of the page that Playwright writes for a failed test, cut to 1,500 characters. Both go to the brief of the case.
- **The locator belongs to the cause.** Two cases that wait for different elements have different signatures; ids and numbers inside a locator still do not count. A case that now waits for the next element fails for another reason, so the fix helped.
- **The e2e writer judges every failing case of a file in one call**, not one cause at a time: the test files that hold failing cases, those of the chosen cause first, up to 50,000 characters of test files and 30 cases. It corrects the tests that are wrong and names each case whose fault is in the application, one line per case with the file and what must change. Its brief follows section 6.4: these test files and their helpers in full, the screens of the owner slices, the rest as surface; it may ask for files, and the file scout picks for it.
- **Corrected tests run before the coder is asked.** When the writer changed tests, IT and ST run at once; no model is called for that. Fewer passing cases undo the change. More passing cases and no fault named in the application end the round without the coder. Otherwise the coder gets the cases that were named, up to twelve, with the writer's report.
- A change of the tests that a gate refuses is sent back once with the reason.
- When the next round has the same cases with the same messages, the writer's last report is used again, once, instead of a new call.
- The tests may read the API keys the application itself reads from the environment (names ending in `_KEY`); the sandbox gives both the same value. The brief names them.
- An IT test does not rely on an id the database assigns or on a name the start data already uses; the coder asks the test writer to correct such a test instead of bending the code.

### 6.7 The root cause, the smallest change, nothing that passes gets worse

Neo's rule for every fix (2026-12-25): find the root cause first, then cut like a surgeon; no regression. A check of the system step found four ways to lose a passing case, all closed in code, because a prompt alone does not hold.

- **Per case, not per count.** Corrected end-to-end tests were kept when the number of passing cases did not fall, so eight new ones could hide one lost. Now one ST case that passed and does not pass any more undoes the correction. The writer gets it back once, with the cases it broke and what they reported. A correction of end-to-end tests runs ST only: nothing IT reads has changed.
- **The test of a passing case is not touched.** An answer replaces whole files. When it changes the body of a test whose case passes, code puts the old body back before anything runs; only the failing cases and shared helpers can change.
- **No case is switched off.** A correction that adds `test.skip`, `test.fixme`, `test.fail` or `test.only` is refused, and so is a corrected test that checks nothing any more (no `expect`) although it did.
- **A regression takes back the test change too.** When a fix of the coder breaks a passing case, the production files go back, and so does every test file that holds a broken case and was changed in the same attempt.
- The prompts of the coder and the e2e writer ask for the root cause in one sentence of `note`, and for a change of only what it needs.

### 6.8 What was paid for is tested

Finding of RUN-0025 on a copy (2026-12-25): the coder's answer with 15 corrected files (about 150,000 tokens with the call that asked for files) also held two questions about tests. The questions went to the e2e writer first, the token budget was used up, and the step stopped before any test ran on the 15 files. They were taken back as "not proven", although type check, tests and gates cost no token.

- A question of the coder that cannot be asked, for the budget or because the model is not available, does not stop the attempt. The change is type checked and tested first; the stop comes with the next call that needs a model.
- A stop that takes back a change no test has judged writes it down as the last `coder-files` transcript. A resume tries such a change before it asks a model: it goes through the same checks as a new answer, and a case it breaks undoes it. A change that was tested and did not help is not kept.
- A transcript with a masked secret is not used.

### 6.9 Missing unit tests are owed, they do not hide the result

Finding of RUN-0025 on a copy (2026-12-25): the same 15 files passed the type check, lint and the unit tests, then the coverage gate refused them: two new files (a screen's missing service and its domain rule) had no unit test. IT and ST did not run. The coder may not write tests, and in the system step nobody else was asked, so a fix that needs a new domain or application file could never pass. A slice already asks the test writer (spec 44 10.10).

- When coverage is the only gate that fails, IT and ST run all the same and decide whether the change is kept. The files under the limit are written down as owed, in the checkpoint too.
- Before the system step may end, the test writer writes the unit tests of the owed files, one call per slice, at most twice. Type check, lint and coverage must then pass. If they do not, the step stops with that reason; it never ends as done with a file owed. A stop half way (the token budget) keeps the unit tests already written when they pass, and a resume asks only for the files still under the limit.
- Every other gate refuses a change before IT and ST, as before. The limit itself does not change.

### 6.10 A killed run loses nothing, and one failure is not paid for twice

Finding of RUN-0025 on a copy (2026-12-25): ST at 43 of 45, then no IT or ST run for 13 calls. Lint refused a byte order mark in a template string of an integration test (`no-irregular-whitespace`). The test writer wrote the escape `\uFEFF` in its answer, but the answer is JSON, so the escape became the character again: no answer could pass. The same failure was sent four times. The run was then killed by hand, and two more things showed: the 1.02 million tokens of the killed process were in no counter, and a resume would have put the workspace back to its last commit, without two fixes that IT and ST had already proved.

- **Text is not white space of the code.** The lint configuration of the stacks allows irregular white space in template strings and in JSX text, as ESLint does in plain strings by default. Such a character is data there (a byte order mark, a full-width space in a Japanese name). Between tokens it is still an error.
- **The same failure of the test files is sent to the test writer once.** When a type check or lint failure inside the test files comes back unchanged at the next attempt, the step stops with the files named, instead of paying for it again.
- **Tokens are counted at every call.** The number is on disk after each call, so a killed process does not lower it and the budget holds over a resume.
- **A resume of the system step tries the files a killed run left.** The workspace goes back to the last commit first, and IT and ST measure it. Then the files that differed are put in and judged by the same checks as a new answer, without a model; a case they break takes them back. This holds when every case of the committed state passes too: what is left then is a fix of a review finding, and it was dropped without a test until the same day. A half-written slice is still thrown away (spec 44 section 10.2).
- **A decision also wins over a test case that is older than it.** The brief said this only about the Basic Design. The e2e writer kept a system test that searches by two dates a decision had left out of the search conditions, and the coder then built that search.

### 6.11 The review reads what every resume changed

Finding of RUN-0025 on a copy (2026-12-25), before its last review was paid for: the reviewer of the system step reads the difference to the start of the step, and a resume starts the step again. The fixes that earlier stops had kept and committed were in no difference any more. With all cases passing, the last resume would have found nothing to review and the run would have ended as done, with 26 production files that only the access sweep had partly read.

- The difference starts at the last commit of the workspace that is not a system step in progress: the last slice, or the end of the last finished run. So a resume reviews all fixes of the step, whoever made them.
- Production files come first in the difference; test files take the room that is left.
- The rest of the step (undo, the history shown to the coder) still starts from the state of this resume.

### 6.12 A review ends: every finding gets an answer

Finding of RUN-0025 on a copy (2026-12-25): with IT and ST green, six reviews and three fixes (898,000 tokens) did not end the step. The last review repeated three blockers word for word. Each had its own cause:

- "The controller is registered nowhere" was wrong: the module that registers it was cut from the difference (60,000 characters), which only named it.
- "The service hours are judged in UTC" was held by a unit test that gives its times in UTC. The coder asked for the test to be corrected, but in this step a question on a unit case was answered with "fixed since their slice" and reached nobody.
- "The time shown is nine hours off" was right. The coder fixed two of six findings and said nothing about it, and nobody noticed before the next paid review.

Rules of the system step:

- **The reviewer sees more, and does not guess about the rest.** The difference of this step may hold 120,000 characters. A file named as not shown exists and is no evidence of a fault: no finding rests on what it might lack.
- **Every finding gets an answer.** The coder fixes it, asks for the test that stands in the way, or lists it in `disputes` with the file and line that show it is wrong. A finding whose file did not change and that was not disputed goes back to the coder once, before the next review is paid for. The next review reads the disputes and drops a finding that the evidence settles; one it raises again still blocks.
- **A question on a unit case about a finding reaches the test writer**, who judges it against the design. When the test changes, the case may be red until the code follows; the other fixes of the same answer are kept.
- **A later review reads what changed.** From the second review of a kind on, the difference holds the files changed since the last one and those with an open finding. A second access sweep reads only the files whose finding is still open: a changed file is in the difference of the step's own review, which has the same security checks.
- The test writer is asked for tests of a right (spec 44 10.36) when the text of a finding is about rights, not when only the path of its file has such a word.
- A passing run of IT and ST is written to the progress of the run too, not only a failing one.

### 6.13 A review is paid for once

Finding of RUN-0025 on a copy (2026-12-25, 12:21 to 12:34, 752,000 tokens): the rules of 6.12 worked, but the step met the token limit before its end.

- The access sweep raised four blockers and the coder was told of two. The other two were right (every time shown nine hours off, a refused update that is not logged), but they were no security matter, so spec 44 10.31 dropped them: paid for and thrown away, for the second time.
- The tests of the fixed access behaviour are asked for before the reminder of open findings. A finding the coder left open would be described by a test, for about 170,000 tokens, before it is fixed.
- Nothing of a review was kept over a stop. Each resume read the whole difference and all access files again (about 176,000 tokens), also what the last resume had found clean, and the open findings were lost.

- Nobody could tell from the files of the run whether IT and ST had passed on the last change: a passing run left no trace.

Rules of the system step:

- **The first access sweep keeps every blocker.** This replaces the filter of spec 44 10.31 and 10.33 for the first sweep of a design. A later sweep keeps what is a security matter; another blocker it raises is written to the advisories of the report, so the step still ends. Remarks of the sweep that do not block and are no security matter are left out as before.
- **A passing run of IT or ST leaves a line** in the transcripts of the run, with the number of cases.
- **The reminder comes first.** When IT and ST pass, the findings nobody answered go back to the coder before any test is written for the fixes: a test written earlier would describe behaviour that is not there yet.
- **The reviews are part of the progress of the run.** The checkpoint keeps, for the review of the step and for the access sweep, a hash of each file as it was read, the findings of the last review, those still open, the disputes, and the findings that still get IT tests. A resume sends the open findings to the coder first, and its next review reads only the files that changed since and those with a finding. A finding stays open until a call that carried it came back, so a stop in between loses nothing.
- The number of reviews is counted per resume, as before.
- The kept reviews hold only for the same design: when a document, a decision, a test case or a review checklist changed, everything is read again. A checkpoint of an older harness has none and is read in full once.

### 6.14 What a brief says it shows, it shows

Finding of the car booking project (RUN-0005, 2026-12-25): SL-07 used 798,568 tokens in 13 calls and did not get green, where the six slices before it took 237,000 on average. The screen called `listDepartments` and `registerUser`, the fake of its test offered `listDepartmentOptions` and `createUser`. Two names, and nobody could repair them:

- The coder asked for the screen three times and never got it. The files an error names had filled the 120,000 characters of the file part, because the output of a unit test run also lists every test file that **passed**. The screen fell out of the text at the end, but the harness still counted it as shown in full, so it took the question for answered.
- The coder had written the screen without seeing its test: the files it had asked for used the budget, and the test was cut to its surface.
- The public surface of `ApiClient` ended at a method that returns a function (`(): () => void`): the arrow of the return type was read as the start of a body, and every method after it was lost without a word.
- The test writer had seen the API client in its first call. That answer was refused as a whole (it held a masked value), nothing was written, and the next call counted as a retry, whose brief leaves out what is around the slice. It then invented the names.
- A fake that is cast (`as unknown as ApiClient`) hides such a difference from the type check.

Rules:

- **A file counts as shown in full only when its text is in the brief.** The files that are never dropped have the limit of the file part, 120,000 characters, in this order: the files the role asked for, the test files of the slice (for the coder), the files an error names. One that does not fit is treated like any other file without room: its surface, or its name with the words "ask for it"; a question for it is a real question.
- **A test file the runner lists as passed is not a file the error names.**
- **The coder always sees the test files of its slice in full**, within that limit.
- The arrow of a return type is part of the signature. A body starts at an arrow only after an assignment.
- **A retry of the test writer is a call after something was written.** Until then its brief is that of a first call.
- The test writer is told that a masked value (`⟦SECRET-1⟧`) cannot be copied and that it chooses a value of its own that fits the rule under test.
- **The architect that splits a stalled slice sees its test cases in full** (precondition, input, steps, expected), not only their ids: it has to put each case with the part whose code makes it pass. In SL-07 it got the ids alone and said that its assignment was a guess.
- **The test of a screen uses the real `ApiClient` with a fake `fetch`**, as the test of the scaffold does. The design names the routes; the names of the client's methods are the coder's choice, so no test depends on them.

### 6.15 A setting without a value is not a fault of the code

Finding of the car booking project (RUN-0005, 2026-12-25): the smoke case failed three times and the run stopped, after 680,120 tokens, about 456,000 of them on fixes. The design names three settings for the first administrator: `INITIAL_ADMIN_LOGIN_ID`, `INITIAL_ADMIN_PASSWORD` and `INITIAL_ADMIN_NAME`, and says that no account is made when one is missing. The environment of the step gave the first two (spec 44 section 10.44 knows the endings `_LOGIN_ID` and `_PASSWORD`) and not the third. The backend said so in its log at the first run. No agent could repair it: a default in the code contradicts the design, `compose.yaml` is protected and is not used by the step anyway, and the test was right. The integration tests were green because each sets the three values itself.

Rules:

- **An account has more than an id and a password.** For a `<ROLE>` whose `_LOGIN_ID` and `_PASSWORD` the application reads, `<ROLE>_NAME`, `_FULL_NAME`, `_DISPLAY_NAME`, `_NAME_KANA`, `_EMAIL` and `_MAIL_ADDRESS` get a generated value too, when the code reads them without a default. The end-to-end tests may read them.
- **The step starts the application as its README does.** A setting the application reads and `.env.example` gives a value gets that value, unless the step sets it itself. So a setting of any other kind has a place where the coder can give it a working value. A generated value always wins over the example.
- **Nothing else is made up.** A setting such as a fixed clock or an environment name works when it is absent and breaks on a random word.
- **A failure that names such a setting is told as what it is.** When the output of an early or smoke case names a setting that the code reads without a default and the step gives no value, the end-to-end writer is not asked, and the coder is told the name and the place (`.env.example`). When the next run still names it, the fixes end: more turns would pay for the same answer. The stop names the setting.

### 6.16 A question for a file costs one answer, not the slice

Finding of the car booking project (RUN-0005, 2026-12-26). SL-10 to SL-12 used 394,000 tokens each on average, SL-01 to SL-06 237,000. Part of that is a workspace that grows; the rest was paid for nothing:

- **Files that were asked for pushed out the files shown before.** The first brief of SL-11 showed `reservation-repository.ts`, `reservation.ts` and `usage-period.ts` in full. The coder asked for 23 others and got them, but the second brief had dropped the first ones: the asked files went first and used the budget. The coder then wrote 12 files, one of them the repository it had seen a call before; the answer was refused as a whole (81,000 tokens), and the next call asked for the other two again (56,000).
- **A new slice begins with a question.** In SL-08 to SL-12 the first call of the test writer only asked for files five times out of five, that of the coder four times out of five: 23,000 and 43,000 tokens each. Section 6.5 left new slices out for want of a measure; this is the measure.
- **A coder is called to change nothing.** The coverage gate failed in SL-11, the test writer added the missing tests, and then the coder, moved to the strong model, got the whole brief (61,000 tokens) and sent a file back as it was so that the gates would run again.

Rules:

- What a brief showed in full stays in full in the next calls of the same attempt, after the files asked for and within the limit of 6.14.
- The file scout also runs before the first call of the test writer and of the coder in a new slice that builds on another one. Its prompt says what new code on top of a system needs to see.
- When the test writer changed the tests for the coverage gate, the steps and the gates run again before anybody is asked. The coder is called when they still fail. The number of such rounds has the limit it had.

The measure is the ledger: calls with the result "asked for files" and tokens per finished slice, against the numbers above. When the scout does not lower them, it is taken out of new slices again.

### 6.17 A small correction gets a small brief

Finding of the car booking project (RUN-0005, 2026-12-26). SL-14, the booking itself (26 cases, 22 files), was green on the first design but used 661,717 tokens before its early cases. Its writers were called for corrections as small as one date format and one `override`, and got about 100,000 characters of files each time.

- **A question about a test.** The brief of the answer shows in full the test files that hold the cases asked about, the files the question names, and the tests of the slice that import a named file; then the other tests of the slice as far as half the usual budget allows. What they import is shown as surface, everything else by name. The files the test writer asked for while it wrote the tests are not repeated (two calls of 73,000 tokens in SL-14). It may ask for more, as always.
- **A form error in new tests** (a case without a test, an integration case in the wrong place) is corrected with the tests it wrote, without the files it asked for before. After a run of the tests the files stay, because the cause may be in them.
- **A test file that existed before the slice may be changed for the slice** although it names no case of it: SL-14 changed what a screen hands over, so the test of that screen had to change. Only a new test file has to name a case of the slice.
- **The settings of the application are in the brief of integration tests**: each name the code reads, the file that reads it, and the value an existing integration test gives it, without values of secrets. In SL-14 the test writer guessed the format of the fixed clock and signed in with the account of the scaffold instead of the first administrator of the design.

### 6.18 The end-to-end writer reads before it writes

Finding of the car booking project (RUN-0005, 2026-12-26). SL-15 used 905,063 tokens in 20 calls. No fault of the application was found: the end-to-end writer guessed a date format wrong twice, ISO 8601 for the API and `YYYY-MM-DD` for a filter of a list, where the application takes `YYYY/MM/DD`. In its first answer it had asked for the screens in `needs`; in the early step nobody read that field, and the answer counted as cases without a test. It then wrote the tests with the note that the screens "were not shown, so these points are assumptions". The second wrong format came after its only turn, so the coder paid two calls of 77,000 tokens for a fault that was not in the code.

- **The writer of early ST cases may ask for files**, when it writes and when it judges a failure, by the rules of 6.4. What it asked for stays in its briefs for the slice.
- **The scout picks files before it writes the cases** (6.5): the screens the cases go through, those that create their data included, and existing tests that prepare the same data. The smoke case is written without it.
- The prompt says that a format is read in the code or in a test that passes, never assumed.
- **Each new failure is read by the writer first.** It has as many turns as the coder, because after a correction another case can fail for another fault of the test.
- The failure names the test files that hold the failing cases, so the brief of the coder shows them.
- **Coverage that tests do not raise goes to the coder.** The first time, the test writer adds tests, as before. When the coverage of the same files has not risen after that, the uncovered code is not reached by what the tests call; only the coder can change it. In SL-15 the test writer was called three times (about 110,000 tokens) for a wrapper only the coder could remove.

### 6.19 The scout knows who reads

Finding of SL-16 to SL-18 (RUN-0005, 2026-12-26). The first call of the test writer asked for 10 or 11 files in every slice, about 43,000 tokens each time, and none of them was among the 12 the scout had picked. The scout had named mostly production files, whose signatures the brief shows anyway; the test writer needed the existing tests of the same screen and service, their fakes, the reset of the database and the test that fixes the clock.

- The brief of the scout says that its picks are for a **test writer**: existing tests and helpers come first, at most four production files after them.
- The helpers that a picked test imports are given with it, by code, as far as the budget for asked files allows.

### 6.20 What a killed run left survives a second stop

Finding of the car booking project (RUN-0005, 2026-12-26). The system step was stopped by hand after the end-to-end writer had written the four cases without a test and corrected three wrong ones; nothing of it had been committed. The resume put the workspace back to its last commit and kept those files in memory, to try them after IT and ST (6.10). Before that point it asked the writer for the same four cases again (60,966 tokens). A second stop there would have lost all the files, because the workspace no longer held them and nothing else did.

- **The files a killed system step left are on disk until they were tried**, in `leftover.json` of the run, which git ignores. A later resume adds what the workspace holds to it; the newer text of a file wins. The file goes when the change was judged. It goes too when a slice has to be built again: a half-written slice is still thrown away.
- **A case that has a test among these files is not written again.** The end-to-end files that hold a case without a committed test, and new files beside them that they may import, are put in before the writer is asked. The usual checks of the suite read them. All other files wait for the first IT and ST, as in 6.10.

### 6.21 A run that fails with every test passed says why

Finding of the car booking project (RUN-0005, 2026-12-26). After a fix of the final review all 83 integration tests passed and the step still ended with an error. A test expects the application to refuse three wrong settings; each refused start had already begun a database connection, which went on trying after the test file had ended. The runner said so once ("You are trying to `require` a file after the Jest environment has been torn down. From test/it/clock.it-spec.ts"), and then the connection repeated its own error 24 times. The text for the coder keeps the end of the output, so it held only the repeated error. The coder asked for a dozen files and had to guess the cause. It guessed right.

- **When every test that ran passed and the runner ended with an error, the text says that**, and each line of the output is given once (lines that differ only in numbers are the same line). The cause and the name of the file are then in it.
- The conventions of the NestJS stack say that nothing a test file starts runs on after it, and how a start that must fail is tested.

### 6.22 A change costs what it changes

Finding of the car booking project (RUN-0034, 2026-12-26). One new input field, about 400 changed lines, used 1,313,174 tokens and was not finished: SL-03 250,000, SL-10 601,000, SL-14 463,000 up to its stop, SL-15 not begun. 24 % went to five answers that only asked for files. Three causes are repaired here:

- **A slice whose design did not change has nothing to code.** SL-15 is affected only because one step of an integration case was worded for the new field; none of its design items changed. When a slice is done again and no design item of it was changed or added, its steps and gates run first, and the coder is called only when they fail, with that failure. When the slice changed no file at all, there is no diff and no review. An added design item is therefore listed in the change notes like a changed one.
- **A stored value has a writer and a reader.** The scout named the record of a booking in SL-10 and SL-14 and not the repository that fills it; the coder asked for that file both times (64,000 and 83,000 tokens). In a slice that is done again, the infrastructure files that import an infrastructure file shown to the coder are shown with it, by code. The prompt of the scout says to follow a new or changed field from the screen to the table.
- **A request that becomes invalid breaks the tests of other slices.** The number of passengers is required, so every test that books without it gets status 400. This was found by the early IT and ST of SL-10 and cost five calls (about 310,000 tokens). The brief of the scout for the test writer, and what the test writer reads about the change, now say to correct the existing tests and helpers that send the old request in the same answer. End-to-end tests stay with their own writer.

Not changed here: the slices of one Decision Record still run one after the other, each with its own tests, code and review.

## 7. The harness is tested without paid runs (PR 47.5)

### 7.1 Recorded runs

- A sandbox step that does not pass is kept whole in `runs/RUN-####/sandbox/NNN-<step>.json` (`impl/recorded.py`): cases, output, exit code, with secrets and personal data masked as in the transcripts. The output is cut at 200,000 characters a stream. The files stay local, like the transcripts.
- A **record** is such a result, cut to what shows the finding, in `tests/fixtures/recorded/`, with the finding, the run it came from, the gate that reads it and what that gate must answer. A test replays every record of the folder. The repository is public, so a record is read for customer data before it is committed.
- A new finding adds its record first; the gate must fail on it before the fix. The findings of 10.45, 10.47 and 10.48 of spec 44, and the routes of spec 45 section 5, are the first records. When the original output is gone, the record is built from the text the finding quotes and says so in `source`.

### 7.2 A small reference project

`reference/equipment-loan/` holds a complete small system (equipment loans) in Japanese: two roles, one master, one transaction, ten ST cases, about four slices. The customer's text and the answers of the document agents are kept as TOML. `masterba reference-project --project PRJ-###`, in a work tree that `masterba doctor --init` prepared, creates the project and runs the four document stages with those answers, so every gate, link, version and workbook is real and no model is called.

The design settles what earlier runs stopped on: the paths of every API, the first account of each role, the start data, the error contract. A run that stops there shows a fault of the harness, not of the design.

A change of the harness is proven on it before a run on a large project: `masterba run impl` on the reference project is the paid step, and its report gives the measures of section 10.

### 7.3 First runs of the reference project

**2026-12-24, RUN-0005** (Claude through Claude Code: Opus 5.6, Sonnet 5.6, Haiku 5.5). Stopped after two minutes, before any code, at about 240,000 tokens. What it showed:

| Finding | Kind | Fix |
|---|---|---|
| Every call carried about 24,500 tokens of the person's own Claude Code set-up; a brief of 14,000 characters was counted as 41,000 tokens | harness | `--safe-mode` (spec 42) |
| The message of a failed sign-in was in no document | reference design | the message is in the Basic and the Detail Design |
| The names of the database address and of the signing secret were reported as a gap, although the scaffold fixes them | harness | the reader gets the stack conventions, which name them |
| The propagation of DR-0001 stopped at the second document on `team_token_budget`; the stop did not say so, the tokens were not in the run's count, and a resume would have asked for a new decision | harness | section 4, "What a DR costs" and "A propagation that stops half way" |
| A relative `--root` and a work tree without templates failed with an error that did not help | harness | the root is resolved; the command names `doctor --init` |

**2026-12-24, second run** (after `--safe-mode`). The design was settled by one DR, propagated to four documents within the budget, at about 13,600 input tokens a call instead of 41,000. SL-01 then stalled: the coder asked for about 25 files, was shown the first 8, asked again, and the harness took that as its answer and ran the tests on unchanged code; eight coder calls wrote no file. The files of the `identity` context were not in the brief, because the slice names no domain element. Fix: "Ask for a file" and "Files to create" in section 6.4.

**2026-12-24, third run.** SL-01 to SL-03 became green. Calls were lost on three things the harness could have said before: the role code in another case than the design's (spec 45 section 5), the coverage of a repository interface (spec 44 section 7), and, on every new screen, the lint rule against setting state directly in an effect. For the last one the conventions of both stacks now show how a screen loads its data; the example passes the scaffold's lint and type check.

**2026-12-24, RUN-0025 on a copy.** The redo of 7 slices after a narrow DR stopped at the token cap after three. An integration test of the service hours failed twice for its own mistakes, about 80,000 tokens each: its instants were in UTC (`07:59Z` is 16:59 in Japan), and it called a seed use case with an input it no longer takes. The conventions of both stacks now say both. Of the 1.02 million tokens, 379,000 went to seven calls that only asked for files, each for other files than before; most of them had been shown by name only. A cheaper way to pick the files before the full brief is sent is open.

**2026-12-24, RUN-0025, the fourth try.** An integration test failed with `Expected: 200, Received: 403` and nothing else. Three places in the code answer 403, each with its own message, and the test did not show which. A coder that has to guess pays a round per guess. The conventions of each stack now ask an integration test to compare the status and the body in one assertion, so the failure carries the server's message.

## 8. Refactoring

`team/impl_system.py` and `team/impl_loop.py` hold the loop, the briefs, the gates and the fixes of 48 findings together. They are split along the lines above, with no change of behaviour in the split itself:

| New module | Holds |
|---|---|
| `impl/preflight.py` | model and sandbox probes |
| `impl/recorded.py` | sandbox results kept on disk |
| `reference.py` | the reference project |
| `impl/readiness.py` | the review's answer, its gate, manual cases |
| `pipeline/impl_readiness.py` | the review inside a run, one DR for its gaps |
| `impl/causes.py` | signatures, grouping, gain |
| `impl/surface.py` | the public surface of a source file |
| `team/impl_context.py` | what a run carries: context, statistics, the change of a DR |
| `team/impl_briefs.py` | the briefs of the coder and the writers |
| `team/impl_early.py` | the runs of section 5 and their fixes |
| `team/impl_slices.py` | the loop over the slices |
| `team/impl_system.py` | only the loop of the system step |

Each split is a commit of its own, and the existing tests pass unchanged.

## 9. Delivery

| PR | Content | Done when |
|---|---|---|
| 47.1 | Preflight, `impl-check`, `impl/causes.py`, ledger, cause of a stop | a dead model stops the command before a run is opened; the check runs on a stopped workspace with no model configured |
| 47.4 | System step by cause, selected cases, best state, stop on no gain | a fake run with one cause behind many cases runs the few first; a worse state is never kept |
| 47.6 | Smaller briefs | on the recorded requests of RUN-0025 the mean coder request is at most half as long, and no file an error names is missing |
| 47.2 | Design readiness, one DR for all gaps, manual cases | the HR account circle is found on a design that has it, before the architect |
| 47.3 | Early IT and ST | a sign-in fault stops the run at the first path, not after the last slice |
| 47.5 | Recorded runs, reference project | the records fail on the old gates and pass on the new ones; the reference project passes every document gate with no model |

The PRs are built in the order of the table. 47.4 comes early because the stopped run RUN-0025 already has all its code and gains from it at once.

## 10. How the effect is measured

No total saving is claimed here; it is measured. The base is section 1.1. On the reference project, before and after: tokens to `done`, number of resumes, tokens per stage, and the slice at which the first IT and ST result is known. For RUN-0025 the measure is passing ST cases per million tokens from 23.91 million on.

## 11. Limits

- The readiness review is a model's reading; it will miss gaps. Section 5 is the second net.
- Early IT and ST cost sandbox time. Tokens are what is saved, not always wall-clock time.
- No rule here loosens a gate, a test or an access rule to raise the count of passing cases.
