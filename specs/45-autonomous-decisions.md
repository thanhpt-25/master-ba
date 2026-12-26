# Spec 45 — Autonomous decisions: MasterBA decides what it produces

Status: v0.1 (2026-12-18), from the owner's direction of 2026-12-18. Sources: [44-implementation-phase.md](44-implementation-phase.md), [07-change-management.md](07-change-management.md), [13-customer-questions.md](13-customer-questions.md), [15-phase-review-gates.md](15-phase-review-gates.md), [30-sensitive-data-guardrails.md](30-sensitive-data-guardrails.md).

## Goal

MasterBA is autonomous by nature. The owner's rule, binding for every stage:

> Decisions about **building MasterBA** (specs, harness design, merges) are the owner's. Decisions about **what MasterBA produces in a run** (the APIs of the generated app, CSV headings, authorisation fixes, Decision Records) are MasterBA's. They are never brought to the owner.

Until now a run stopped for a human whenever it met a gap: a design that did not say enough, a coder question, a gate that kept failing. Spec 44's live runs (RUN-0025) showed the cost: each stop was a message to the owner about something the team could decide from the documents. This spec makes the team decide, record why, and go on.

## Non-goals

- No change to who approves a **customer requirement**: BRD and SRS content comes from the customer; the team never rewrites a requirement.
- No change to the phase review gates of spec 15: a human may still review a stage **after** its run.
- No unattended deploy, no push to an outside host, no use of credentials the project does not hold.

## 1. Who decides what

| Kind of decision | Owner | Examples |
|---|---|---|
| How MasterBA is built or released | The owner | a spec, a harness design, merging a PR, the budget ceiling, model keys |
| What a run produces and how it resolves its own problems | MasterBA | an API the design lacks, a CSV heading, a login or scope rule, an ambiguous screen, a failing gate, a slice plan that needs changing |
| What the customer wants | The customer (through the question ledger of spec 13) | a requirement, a business rule that is not in the documents and has no safe default |

When a gap falls in the third row and a safe default exists, the team takes the default, records it as an assumption (spec 13 section 6.1) and goes on; the question stays in the ledger for the customer.

## 2. Autonomous Decision Records

A gap in the design is settled by a Decision Record, like any change (spec 07), with these differences:

- The **decision agent** (a strong-tier role) proposes the DR from the gap, the documents and the earlier DRs, and states the rationale in one paragraph. It is approved by `masterba:decision-agent`, recorded as the approver, and propagated by the normal propagation path (single or batch).
- The DR carries `trigger = design_gap` and a `source` that names the run and the case or gate that exposed the gap.
- **Fail closed.** A decision that touches access, money, personal data or the working-hours rules (for example DR-0014) may only make the system stricter or equal. It may never loosen a rule to make a test pass. A decision that would do so is refused and the case is reported as a known gap.
- **Bounded.** At most `autonomous_dr_limit` DRs per run (default 10) and never one that removes a requirement, a screen or a test case. A run that reaches the limit finishes the stage with the remaining gaps listed.
- Every autonomous DR is shown in the run report and in the dashboard under "decisions made by MasterBA", with its rationale, so the human reviews them after the run, not during it.

### 2.1 What PR 45.1 builds

- **When.** After `run_impl` escalates, the run is not handed to a human yet. If the reason is one the team can settle (a slice that stays red, a gate that keeps failing, a test writer that cannot reach a valid red) the **decision agent** (`Role.DECISION_AGENT`, strong tier, prompt `agents/impl-decision.md`) reads the escalation, the design items, the test cases and the decisions in force, and answers with `submit_gap_decision`: whether this is a design gap, and if so a description, the decision, a one-paragraph rationale, the design items or requirements it touches (`items`), the guarded topics it touches (`access`, `money`, `personal_data`, `working_hours`) and its `effect` on them (`stricter`, `equal`, `looser`), and whether it removes anything. Reasons of section 4 (budget, sandbox, unreadable model answers) never reach the agent.
- **Checked by code.** The decision is refused, and the run stops with the gap listed as a known gap, when its `effect` is `looser` on a guarded topic, when it removes a requirement, screen or test case, when it names no item or an item that does not exist, or when the run already made `autonomous_dr_limit` DRs (`ProjectConfig`, default 10; 0 turns the agent off). A decision whose text speaks of a guarded topic (roles, permissions, 権限, amounts, personal data, working hours) is treated as touching that topic whatever the agent says.
- **Recorded and applied.** A kept decision becomes a DR with `trigger = design_gap`, approved by `masterba:decision-agent` with the agent's rationale, and `source` naming the run and the escalation. It is propagated through the normal path (`propagate_dr`, the same writers and QA as a human's DR), then `run_impl(from_dr=...)` re-runs only the affected slices (spec 44 sections 9 and 10.3). This repeats until the run is done, a reason of section 4 applies, the agent sees no gap, or a check refuses.
- **Entry points.** `masterba run impl` and the dashboard's run job both go through this loop (`run_impl_autonomously`); the result lists the DRs it made (`decisions`).
- **Not in 45.1.** Answering the coder's questions with the decision agent (section 3 item 2) and the dashboard list of section 2 (45.5).

### 2.2 What PR 45.5 builds

- **The run report.** `CodeReport.decisions` lists the autonomous DRs of the run (approved by `masterba:decision-agent`, whose `source` names the run, or the DR the run applied): id, status, description, decision, rationale and source. `CodeReport.replanned` lists the slices the run split (section 4.1). The Excel report (`masterba export code-report`) gets a sheet MasterBAの判断 with the same rows, only when there is at least one.
- **The dashboard.** `GET .../code/decisions` lists every autonomous DR of the project, newest first, with the same fields. The tab 実装 shows them in a panel "decisions made by MasterBA" (MasterBAの判断) with the rationale and a link to the DR, so a person reviews them after the run. A finished job's result and the run list show the decisions and the stop reason of section 4.

## 3. What the team resolves by itself

1. **A design gap** (the coder or a test needs an API, a field or a rule the design lacks): the decision agent writes the DR of section 2; the affected slices re-run (spec 44 section 9).
2. **A question of the coder to the test writer or e2e writer** that they cannot settle: the decision agent answers with the document that decides it, or with the safe default recorded as an assumption.
3. **A test that disagrees with the app** on a title, a format or a value the design does not fix: the app is right and the test is corrected (spec 44 10.19). If the design does fix it, the design is right and the code is corrected.
4. **A code or test that goes beyond the design** (an API or a loosened rule nobody asked for): the gate of section 5 refuses it, or the decision agent records it as a DR when it is a real need.
5. **A gate that keeps failing or a slice plan that no longer fits**: retry with the next group of failing cases, upgrade the model tier, then re-plan the slices of the affected contexts once, before the run stops.

## 4. When a run still stops

A run escalates only for: the token budget; a sandbox or model that cannot be reached; a step that needs a credential or an outward action the project has not been given; a safety limit of section 2; or no progress in two rounds in a row. The escalation message says which of these it is and what a human can do, and never asks about the content of the product.

### 4.1 What PR 45.2 builds

- **Re-plan once.** When a slice stops because it made no progress (still red after the coder's attempts, a gate that keeps failing, blockers that stay, a test writer that cannot reach a valid red) and the decision agent sees no design gap in it, the run does not stop yet. The architect (strong tier, prompt `agents/impl-split.md`, tool `submit_slice_split`) splits that slice into two to four smaller slices, with the stop and the slice's documents in front of it. Code checks the split: together the parts hold exactly the slice's test cases, each once, and every one of its design items (an item may be shared by parts that each build a piece of it); they use only the slice's domain elements; a part depends only on the slice's own dependencies or on earlier parts. The parts get new ids after the highest one, take the slice's place in the plan, and a later slice that depended on the slice depends on all parts. The finished slices and their code stay as they are; the run resumes from its last checkpoint. A split that fails its check three times, or a second stall after a split, stops the run with `no_progress`. A run re-plans at most once (`ImplProgress.replanned`), across resumes.
- **The reasons of section 4.** Every escalated run names one stop reason and what a person can do about it, in the CLI output and the job result (`stop_reason`, `advice`): `budget` (raise `impl_token_budget`, then resume), `unreachable` (the sandbox, Docker or the model gateway could not be used: check them with `masterba doctor`, then resume), `credential` (a step needs a key or credential the project does not hold), `safety_limit` (a decision was refused by the fail-closed checks of section 2, or `autonomous_dr_limit` was reached: review the known gap and the autonomous DRs), `no_progress` (the run re-planned and still made no progress). The advice never asks about the content of the product.

## 5. A gate against code beyond the design

After each slice and after the system step, a deterministic gate lists the routes, exported types and rules the diff adds that no design item, test case or DR names (a new route not in the Detail Design, a regex or length limit wider than the item's field rule, a new role). Each finding is either covered by an autonomous DR (section 2) or the change is undone and the coder is told why. This turns "the coder added two APIs the design lacks" from a question for the owner into a gate result.

What PR 45.3 checks (`impl/design_scope.py`, part of the code gates of every slice and of every fix of the system step):

- **Routes.** The documents' routes are every `METHOD /path` in the active design items (the `exchange` facet of a Detail Design `api` item), the test cases and the approved or propagated DRs. The code's routes are read from the stack's web framework (NestJS `@Controller` / `@Get` ..., FastAPI `APIRouter(prefix=)` / `@router.get` ...). A route the change **adds** to a backend production file must match one the documents name: same method (or none named), and one path ends with the other once parameters (`:id`, `{id}`, `<int:id>`) are made alike, so a global prefix such as `/api` may sit on either side.
- **Role codes.** On an added line that speaks of roles (`role`, ロール, 権限, 役割), a quoted upper-case code (`'SUPER_ADMIN'`) must be one the documents name. When the documents write the same word on a role line in another case (`admin` for `'ADMIN'`), the code is still refused, because a stored role compares exactly, and the message gives the documents' spelling. Finding of the reference project (2026-12-24): the coder wrote `'ADMIN'` and `'STAFF'` for the design's `admin` and `staff`, was told only that the roles are not named, and lost two calls on it.
- **Never blocks on what it cannot judge.** When the documents name no route (or no role on a role line), that half of the gate only writes an advisory. Tests, the frontend and lines that were there before the change are not checked.
- **A design that leaves paths open.** A route is judged only when the design settles paths: it has `api` items and each of them names a `METHOD /path`. Otherwise a route is refused only when its resource (the first fixed segment after `/api` or a version) is one the documents name with another path or method; any other new route is an advisory that lists it. Finding of RUN-0025 on a copy (2026-12-24): one DR named `POST /auth/users`, the only path in all documents, and from then on the gate refused 18 routes of business functions whose items name no path at all (one says "the path is not decided").
- **Until the decision agent (45.1) exists** a finding is refused like any gate failure: the coder gets the reason and tries again. The coder's system prompt lists the rule beside the blocking review checks, so it knows it before its first answer. A wider value rule (a regex or a length limit looser than the item's field) is left to 45.1.

## 6. A run environment that does not give false failures

ST and IT run with a clock inside the working hours of the project's time zone, so a rule such as "staff may sign in 8:00 to 21:00 on weekdays" or "the month closes on the last working day" cannot fail a test because of when the run happens. This holds for every project and every stack; nothing is specific to one project.

- **Settings.** `ProjectConfig.time_zone` (an IANA name, default `Asia/Tokyo`) and `ProjectConfig.sandbox_clock`: `auto` (default), `real`, or an ISO 8601 time with its offset (for example `2026-12-21T10:00+09:00`) where the clock starts. Both are checked when `project.json` is read.
- **`auto`.** When the real time, in the project's time zone, is a weekday between 9:00 and 16:00, the real clock is kept. Otherwise the clock starts at 10:00 on the latest weekday before (the same day after 16:00, the previous weekday before 9:00 or on a weekend). The window ends at 16:00 so a long ST run that starts inside it stays within common working hours. Public holidays are not modelled.
- **How.** Each stack image installs libfaketime at `/usr/local/lib/faketime/libfaketime.so.1`. The sandbox sets `FAKETIME` to the distance in seconds between the moved and the real time (for example `-100425`), so every process has the same clock, whenever it starts. An absolute start (`@<UTC time>`), used before, starts again in every process: Playwright starts a new worker after a failed case, so after one failure the tests of RUN-0005 (2026-12-26, a Saturday) were minutes behind the system, and two correct cases failed with "過去の日時は予約できません". It also sets `FAKETIME_DONT_FAKE_MONOTONIC=1` (timers and timeouts stay real), `LD_PRELOAD` and `TZ=UTC` on the IT and ST container only, so the app, the test runner and the browser share one clock. Unit steps and the throwaway database keep the real clock. The app's configuration gets no variable for it.
- **Recorded.** `SandboxResult.clock` holds the UTC start time when the clock was moved; the system step keeps it in `system.clock` of the run report, and the coder's failure text says the clock was moved so the coder never changes code for the time.

Cases that need a service the project holds no key for (for example an external lookup API) are reported as `skipped: missing key`, not given to the coder. A key, secret or token the generated app reads (a name ending in `_KEY`, `_SECRET` or `_TOKEN`, found in its source or `.env.example`) that the sandbox does not set gets a random test value, the same for the app and the tests; this is general and names no project. In the system step a skipped case is reported in the results and is never counted as failing. A step that runs out of time is a sandbox problem: the run escalates as `unreachable` and the coder and the e2e writer are not asked. libfaketime stays on the system under test and the test runner but not on the browser (a preloaded Chromium keeps a CPU busy and every browser test takes tens of seconds); the browser's pages get the runner's time from the scaffold's `e2e/support/base.ts` (a `test` that shifts `Date` in every page of the context by the difference between the runner's clock and the browser's); the e2e writer is told to import `test` and `expect` from it, and code rewrites the import of any test file that takes `test` from `@playwright/test` before the system step (no model call is spent on it, and a suite written earlier is fixed the same way); the file is protected and refreshed on resume. A model answer cut at `max_tokens` before it called its tool (a model that spends all its output on thinking) is asked once more with twice the room, up to 64,000, and the tokens of both calls are charged; if it is cut again the error says it ran out of output tokens, not that it did not call the tool.

## 7. Delivery plan

| PR | Content | Done when |
|---|---|---|
| 45.1 | `masterba:decision-agent`, `design_gap` DR trigger, `autonomous_dr_limit`, fail-closed check, propagation into the slices that re-run | A fake-model run settles a gap with a DR and re-runs only the affected slices |
| 45.2 | Re-plan once and the escalation reasons of section 4 | A fake-model run re-plans after a stall and stops with a reason from the list |
| 45.3 | The gate of section 5 | A diff with a route outside the design is undone or covered by a DR |
| 45.4 | Sandbox clock in the project's working hours (`time_zone`, `sandbox_clock`, libfaketime) and `skipped: missing key` | An ST suite passes outside the working hours of the host |
| 45.5 | Report and dashboard: "decisions made by MasterBA" | The run report and the tab 実装 list every autonomous DR with its rationale |

## 8. Acceptance criteria

1. A run that meets a design gap, a coder question or a failing gate finishes without a message to the owner, unless a reason of section 4 applies.
2. Every decision the team made is a DR with an approver, a rationale and a source, and is listed in the run report.
3. No autonomous DR loosens a rule of access, money, personal data or working hours.
4. `uv run pytest`, `ruff`, `mypy` and `node --test` in `frontend/` pass.
