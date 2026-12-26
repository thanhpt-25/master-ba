# Spec 44 — Implementation phase: a DDD/TDD agent team builds the system

Status: v0.2 (2026-12-12), approved by the owner with the decisions of section 14. Supersedes the backlog [10-dev-extension.md](10-dev-extension.md) (its sections 3 to 5 are kept and made concrete here). Sources: [00-constitution.md](00-constitution.md), [04-srs-qa-and-team-runtime.md](04-srs-qa-and-team-runtime.md), [05-basic-design-and-tests.md](05-basic-design-and-tests.md), [06-detail-design-and-ut.md](06-detail-design-and-ut.md), [07-change-management.md](07-change-management.md), [15-phase-review-gates.md](15-phase-review-gates.md), [30-sensitive-data-guardrails.md](30-sensitive-data-guardrails.md), [35-qa-convergence.md](35-qa-convergence.md), [37-early-stop.md](37-early-stop.md), [38-patch-revisions.md](38-patch-revisions.md), [42-claude-code-backend.md](42-claude-code-backend.md).

## Goal

Add the last step of the V-model, **Implementation** (製造), after Detail Design. From the approved documents (BRD, SRS, 基本設計書, 詳細設計書) and test specifications (UT, IT, ST), a team of agents builds a working system, frontend and backend, in the tech stack the user picks. Two principles are binding:

- **DDD.** The code is shaped by a domain model taken from the documents: bounded contexts, aggregates, entities, value objects, domain events, repositories and application services. The code is layered `domain / application / infrastructure / interface`, and the domain layer depends on nothing else.
- **TDD.** Tests come first. Every test is written from a test case of the UT, IT or ST specification and carries its id (`TC-UT-0045`). A test must fail before the code for it exists (red), pass after (green), and keep passing after the review changes (refactor).

The owner's decisions of 2026-12-12:

1. Generated code builds and runs its tests in a **Docker sandbox that MasterBA builds itself**.
2. The output lives **in git, like the documents**: per project, versioned, one commit per business action.
3. **Frontend and backend** both.
4. First stacks: **NestJS (TypeScript)** and **FastAPI (Python)** for the backend, React for the frontend; the stack is chosen in the UI and more can be added.
5. The agents run **autonomously, with no human gate** inside the run. MasterBA picks a suitable model per agent role (cheap models for routine work, stronger ones for architecture and review).

## Non-goals

- No deployment of the generated system (no cloud, no CI of the customer). The output is a repository that runs with `docker compose up`.
- No push to an external Git host in this spec. The code stays in the MasterBA work tree; export is a zip download. Pushing to the customer's repository needs credentials and is a later decision.
- No Vue, Spring Boot or .NET in the first version (section 3 makes them a data change, not a code change).
- No human approval step inside a run. The phase review gate of spec 15 still applies **after** the run, as for every other stage.
- The system is not merged or released by MasterBA; the human reviews the code like any deliverable.

## 1. Where the phase sits

```
BRD → SRS → BASIC_DESIGN (+TEST_IT, TEST_ST) → DETAIL_DESIGN (+TEST_UT) → IMPLEMENTATION
                                                                              │
     architect ─► domain model + slice plan ─► scaffold (deterministic, per stack)
                                                                              │
     for each slice:  test writer ─► RED in sandbox ─► coder ─► GREEN in sandbox
                      ─► code gates ─► reviewer ─► (coder fixes ─► GREEN) ─► slice done
                                                                              │
     whole system: IT + ST in sandbox ─► reports (tests, coverage, trace) ─► commit
```

The stage name is `impl` (`masterba run impl --project PRJ-001 --stack nestjs-react`). It may start only when the `detail` phase review (spec 15) is approved, so that it builds on documents the human accepted. It is the last stage in the V order used by impact analysis and the dashboard's V diagram (the 製造 box at the bottom of the V).

## 2. Storage and ids

### 2.1 Folder

A new folder `projects/<project_id>/code/` (added to constitution section 2 in the same PR as the first code):

```
code/
  stack.json              # the chosen stack profile id and its options (section 3)
  domain-model.json       # the architect's domain model (section 4.1), versioned in git
  index.json              # CODE-#### units: path, kind, layer, design refs, test refs, hash
  workspace/              # the generated repository (backend/, frontend/, compose.yaml, README.md)
  reports/RUN-####.json   # test results, coverage, gate results of one run
```

`workspace/` is a normal source tree, committed in the project's git like the documents. It never holds a secret: the sandbox gets only generated test values, and the existing guardrails (spec 30) scan every file before commit.

### 2.2 Ids (added to constitution section 3)

| Entity | Format | Example | Unique within |
|---|---|---|---|
| Code unit (one source file) | `CODE-####` | `CODE-0007` | one project |
| Bounded context | `BC-##` | `BC-02` | one project |
| Domain element (aggregate, entity, value object, event, repository, service) | `<BC>#<kind>.<n>` | `BC-02#aggregate.1` | one bounded context |
| Slice | `SL-##` | `SL-04` | one project |

Code assigns every number, never the model, as for every other id. The ID Stability Rule applies: a file that is deleted is kept in `index.json` with `status: removed` and its number is never reused. A moved file keeps its id (the index maps id to path, the path is not the id).

### 2.3 Trace links

`known_nodes` gains the kind `code_unit`, read from `code/index.json`. Links, all of existing types:

- `CODE-0007 implements DOC-DETAIL_DESIGN-0001#item.12` (production code);
- `CODE-0031 tests TC-UT-0045` (a test file, one link per test case it contains);
- `CODE-0007 realizes BC-02#aggregate.1` is **not** a trace link; domain refs are stored in `index.json` only.

Links are not taken from the model's word. After every green run the index is rebuilt by code from two markers:

- each production file starts with a header comment `@trace DOC-DETAIL_DESIGN-0001#item.12, ...`;
- each test is named or tagged with its test case id (`it("TC-UT-0045 ...")`, `def test_TC_UT_0045_...`, `@pytest.mark.tc("TC-UT-0045")`).

The JUnit XML of the run links a passing test to its id. The RTM gains two columns, "code" and "result".

### 2.4 Commits

One business action, one commit (constitution section 5), new scope `code`:

- `code(PRJ-001): implement RUN-0031 (nestjs-react, 12 slices)` at the end of a run that reached `done`;
- `code(PRJ-001): checkpoint RUN-0031 SL-04` after each green slice (so a resumed run does not lose work; the same convention as run checkpoints);
- a run that escalates commits its checkpoints only, never a red tree as the result.

Test results are written to `TEST_UT`, `TEST_IT` and `TEST_ST` as new document versions with `last_result`, `run_id` and `run_at` per case (spec 10 section 3.2, kept). The diff classifier treats a result-only change as `result_only`, so it never triggers propagation.

## 3. Stack profiles

A stack is **data**, a folder under `stacks/<profile_id>/` (new top-level folder), so that adding Spring Boot or Vue later needs no change to the team code:

```
stacks/nestjs-react/
  profile.toml       # languages, commands, layer rules, allowed dependencies, coverage tool
  scaffold/          # the skeleton copied into workspace/ (package.json, tsconfig, jest, vite, compose.yaml…)
  Dockerfile         # the sandbox image for this stack, dependencies baked in
  conventions.md     # given to every agent: folder layout, naming, test style, DDD patterns of the stack
```

The first two profiles:

| Profile | Backend | Frontend | DB | Unit/IT tests | ST |
|---|---|---|---|---|---|
| `nestjs-react` | NestJS 11, TypeScript, TypeORM | React + Vite + TypeScript | PostgreSQL | Jest, supertest | Playwright |
| `fastapi-react` | FastAPI, Python 3.12, SQLAlchemy 2, Pydantic 2 | React + Vite + TypeScript | PostgreSQL | pytest, httpx | Playwright |

Frontend tests use Vitest + Testing Library in both. `profile.toml` names:

- `commands`: `typecheck`, `lint`, `test_unit`, `test_it`, `test_st`, `coverage`, shell commands run from the workspace root;
- `results`: per command, the files it leaves (JUnit XML for test steps; an Istanbul `coverage-summary.json` or a coverage.py `coverage json` report for `coverage`), as globs relative to the workspace. A step with a `results` entry whose file is missing fails;
- `layers`: path globs per layer and the allowed direction (`domain` imports nothing outside itself and the language's standard library; `application` imports `domain`; `infrastructure` and `interface` import both);
- `allowed_dependencies`: the exact packages and versions baked into the sandbox image. The agents may import only these. Tests therefore run **without network** (section 6);
- `options` the UI shows: frontend `react | none`, database `postgresql` (more later).

The user picks the profile in the UI (section 8) or with `--stack`; the choice is stored in `code/stack.json`. Changing the stack of a project that has code starts a new code tree (the old one stays in git history); it is not a migration.

### 3.1 As built (PR 44.2)

- `nestjs-react`: NestJS 11 (CommonJS; NestJS 12 is ESM-only, which Jest does not handle well), TypeORM 0.3, Jest 30 + ts-jest, TypeScript 5.9, ESLint 10. Frontend: React 19, Vite 8, Vitest 5, Testing Library. E2E: Playwright 1.66 (run in 44.5).
- `fastapi-react`: Python 3.12, FastAPI, SQLAlchemy 2.1, psycopg 3, PyJWT, bcrypt; pytest + pytest-cov, ruff, mypy strict; the same React frontend. `constraints.txt` pins every installed package.
- Every version is pinned (lockfiles committed); `allowed_dependencies` is exactly the union of the manifests, which a test checks.
- Unit tests of both scaffolds run with no I/O (the FastAPI API tests use SQLite in memory); the IT tests need PostgreSQL and pass against `postgres:17-alpine`.

## 4. The agent team

All agents return structured data through a forced tool call, run through `LLM` (so `FakeLLM` tests work), and see documents masked by the guardrails of spec 30. Prompts are `agents/impl-*.md`, skills are `skills/impl-*/SKILL.md`.

| Role | Model tier (section 5) | Input | Output |
|---|---|---|---|
| `architect` | strong | BRD, SRS, Basic and Detail Design (focused views, spec 43), test spec index, stack conventions | `DomainModel` and `SlicePlan` |
| `test-writer` | standard | one slice: its test cases (UT, IT), the domain model part, the stack conventions, the files the slice touches | test files only |
| `coder` | standard, upgraded on failure | one slice: the failing tests, their output, the domain model part, the files it may change | changed files only (patch, as spec 38) |
| `reviewer` | strong | the slice's diff, the gate results, the DDD and security checklists | issues (blocker / advisory), as the QA reviewer |
| `e2e-writer` | light | the ST cases and the screens of the Basic Design | Playwright tests |

### 4.1 Architect: domain model and slices

`DomainModel` lists bounded contexts, and per context its aggregates (root entity, invariants), entities, value objects, domain events, repositories (interfaces in `domain`, implementations in `infrastructure`) and application services (one per use case). Every element carries the design refs it comes from (`DOC-BASIC_DESIGN-0001#item.3`, `DOC-DETAIL_DESIGN-0001#item.12`).

`SlicePlan` orders the work in vertical slices, one use case (or one screen with its API) each, smallest dependencies first. Every slice names its domain elements, its design items and its test cases.

A deterministic gate (`impl/gates.py`) checks the architect's answer before anything runs:

- every `DETAIL_DESIGN` item of kind function, API, batch or screen is in exactly one slice;
- every `TC-UT`, `TC-IT` case is in a slice; `TC-ST` cases go to the end-to-end step;
- every aggregate has a repository; no repository for a non-root entity;
- every element has at least one design ref; no ref points outside the approved documents.

The domain model is rendered to Markdown with a Mermaid class diagram (spec 31 machinery) as `code/domain-model.md`, so a human can read it.

### 4.2 Scaffold

The scaffold is **not** written by a model: `stacks/<profile>/scaffold/` is copied into `workspace/`, then code fills in names from the domain model (module per bounded context, folders per layer). This saves tokens and removes a whole class of build errors. The scaffold must be green on its own (an empty test suite passes, typecheck and lint pass); a test of this repository checks that for each profile in the sandbox.

### 4.3 The TDD loop per slice

For each slice, in plan order:

1. **Test writer** writes the tests of the slice's test cases. Gate: every case of the slice has a test with its id; tests touch only test folders.
2. **Red.** The sandbox runs typecheck and the slice's tests. Expected: the tests are collected and **fail**. A test that already passes is sent back (it proves nothing); a test that does not compile because a domain name is missing is a valid red (the coder creates the name). A syntax error in the test itself goes back to the test writer.
3. **Coder** writes the production code. It may change only the files the slice owns plus shared files the plan lists; it may not change a test (a test that the coder thinks is wrong becomes a question to the test writer through the mailbox, as in the designer/tester loop of spec 05).
4. **Green.** The sandbox runs typecheck, lint and **all** tests written so far. A failure goes back to the coder with the runner's output (JUnit failures, cut to 4k characters per test). Up to `impl_max_attempts` (default 4) per slice.
5. **Code gates** (deterministic, section 7). A failure goes back to the coder.
6. **Review (refactor).** The reviewer reads the slice's diff and the gate results with the checklists `impl-ddd.toml` and `impl-security.toml`. Blockers go to the coder, who changes the code; steps 4 and 5 run again. The settle rule of spec 39 and the QA stall of spec 37 apply: a review that only swaps blockers stops the run.
7. **Checkpoint.** The slice is committed (section 2.4) and marked done in the run checkpoint.

After the last slice: the e2e writer writes Playwright tests for the `TC-ST` cases; the sandbox starts the whole system with its compose file and runs IT and ST; failures go to the coder of the slice that owns the failing screen or API (one round per failure group, same attempt cap). Then the reports (section 9) are written and the run commits.

The loop is a new runtime, `team/impl_loop.py`, built on the existing `Team` (tasks, mailbox, token budget, checkpoint and `--resume`, transcripts), not a copy of it.

### 4.4 As built (PR 44.3)

- **Runs.** An implementation run is a team run like the others (`runs/RUN-####/`, one numbering), with stage `CODE` (`TeamRun.stage` is a document type or `CODE`). It has its own budget and attempt cap in `project.json`: `impl_token_budget` (default 3,000,000) and `impl_max_attempts` (default 4). `--resume RUN-####` keeps the domain model, the slice plan and the green slices from the run's checkpoint.
- **Architect.** The model names elements by `key` and slices by position; code assigns `BC-##`, `<BC>#<kind>.<n>` and `SL-##` (`impl/architecture.py`, which also holds the gate). The detail design kinds that need code are `module`, `processing_step` and `api` (the kinds the documents have); an item that needs no code of its own goes to `left_out` with a reason. The scaffold's contexts (`identity`, `shared`, `health`) are reserved. Three attempts; a plan that still fails its gate escalates and nothing is written under `code/`.
- **Stack data.** `profile.toml` gains a `[workspace]` table: where a context and its unit tests live (`context_root`, `unit_test_root`, with kebab or snake case), the package marker (`__init__.py` for Python), the files no agent may change (manifests, lockfiles, tool configs) and the runner patterns that mean a test file does not parse. `stacks/<id>/conventions.md` is given to every agent.
- **Who writes what.** The test writer writes only files of the `test` layer, the coder only files outside it; a protected file, a path outside the workspace, a generated folder or a file over 60,000 characters is refused and goes back as feedback.
- **Red.** Only the backend and frontend unit tests run (`test_unit`). A valid red: no `TC-UT` case of the slice passes, and no line of the runner output that names one of the new test files matches the stack's syntax patterns. A run that passes without a test for one of the slice's cases is not a red. Every `TC-UT` and `TC-IT` case of the slice must be named in the test files (the IT tests are written now and run from PR 44.5).
- **Green.** `typecheck`, `lint` and `test_unit`, in that order, stopping at the first failure; every `TC-UT` case of this slice and of the earlier slices must pass. The coder gets the failing cases (4,000 characters each) and the end of the output.
- **Not yet.** The coder's questions to the test writer through the mailbox, code gates and review come with PR 44.4 (section 4.5).

### 4.5 As built (PR 44.4)

- **Order per slice.** Red, then green (typecheck, lint, unit tests), then the code gates of section 7, then review. A gate failure goes back to the coder as one more attempt of the green step, with the problems as feedback; green and the gates share the `impl_max_attempts` cap and the upgrade rule. The coverage gate runs the profile's `coverage` step.
- **Coder questions.** The coder's answer may carry `questions` (a test case id and why its test looks wrong). The question goes to the test writer through the mailbox (`question`, then `answer`); the test writer answers in a note and may change test files (the same write rules as in red, and every case of the slice must stay named). The answer and the changed files go back to the coder. At most 2 questions per slice; later questions are refused in the feedback. The coder's code changes in the same answer are applied as usual.
- **Review.** The reviewer (strong tier) reads the slice brief without file contents, the slice's diff against the workspace before the slice (unified diff, at most 60,000 characters), the gate advisories, and the checklists `impl-ddd.toml` and `impl-security.toml` (in `skills/qa-review/checklists/`, same format as the document checklists). It returns issues with a check id, a severity, an optional file path, a message and the change required. Code normalises the report: an unknown check is dropped; the severity is capped by the check; a blocking issue without a required change, or on a test file (the coder may not change tests), becomes advisory; a path outside the diff is cleared. Messages are written in the project's document language.
- **Settle and stops.** The first review of a slice may block on anything. A later review keeps a blocker that was already blocking (same check and path), and at most 5 new blockers whose file changed since the previous review or whose check is `keeps_blocking`; the rest become advisory (spec 39 applied to files). The run stops with `no progress` when a review's blockers are the same set as the previous review's, when three reviews in a row have blocker counts that never go down (spec 37), or when blockers remain after the 3rd review of a slice (`MAX_REVIEW_ROUNDS`). Three green attempts in a row that fail the gates without fewer problems also stop the run. Before each model call the loop compares the role's last cost with the budget left (spec 37 section 3).
- **Stats.** Per slice the checkpoint records review rounds, questions, gate failures and the advisories (at most 20), next to the attempts and upgrades of PR 44.3.

### 4.6 As built (PR 44.5a): frontend in the slices and the system step

- **Frontend in the slices.** A context's screens live in `frontend/src/<context in kebab case>/` (`[workspace] frontend_root`, default `frontend/src`). The slice brief shows those files, the files directly in `frontend_root` (`App.tsx`, `main.tsx`) and the shared folders of `[workspace] frontend_shared` (default `api`, the API client). The frontend unit tests (`*.test.tsx`, Vitest) are written in red and run in green with the backend ones, as the stack's `test_unit` command already does; the coverage gate stays on `domain` and `application`. The stack conventions describe the screens, the API client and the Japanese labels.
- **System step.** After the last slice is green, `team/impl_system.py` runs once per run (kept in the checkpoint as `system_done`, so `--resume` after a system escalation skips every slice):
  1. The **end-to-end writer** (light tier, prompt `agents/impl-e2e-writer.md`) writes Playwright tests in `[workspace] e2e_root` (default `e2e/tests`, files `*.e2e.ts`) for every `TC-ST-` case of the approved ST spec. It sees the ST cases, the Basic Design items, the conventions and the frontend files. A file outside that folder, or an ST case with no test named after it, is sent back; the upgrade rule applies. There is no red step for these tests: the system exists already.
  2. The sandbox runs `test_it` (when there is a `TC-IT-` case) and `test_st` (when there is a `TC-ST-` case and the stack option `frontend` is not `none`). Every IT and ST case must pass.
  3. A failure goes to the **coder** with a system brief: the failing cases, the design items of the slices that own them (plus the Basic Design when an ST case fails), the tests that name them, the files of those slices and the frontend files. The coder's fix must keep every unit test green (typecheck, lint, unit tests, every `TC-UT` case) and pass the code gates over the files changed since the system step began; then IT and ST run again. The same `impl_max_attempts` cap and upgrade rule apply; the run escalates with the cases still failing.
  4. The coder may ask about an ST test: the question goes to the end-to-end writer, which may change its tests (every ST case keeps a test, or the change is put back). IT and UT tests are fixed since their slice; a question about them is answered with that. At most 2 questions.
  The reviewer does not read the system step's fixes (the code gates do); the step's stats (`e2e_attempts`, `fix_attempts`, upgrades, questions, gate failures, the last result of every IT and ST case, advisories) go to the checkpoint and to `ImplResult.system`, and the workspace is committed as `system tests RUN-####` before the final commit.
- Not in 44.5a: the reports, the RTM columns and the Excel report of section 9 (PR 44.5b).

## 5. Model per role

MasterBA chooses the model; the user does not have to. Three tiers, read from the server environment like the current models:

| Tier | Environment | Default when unset |
|---|---|---|
| `strong` | `MASTERBA_STRONG_MODEL` | `MASTERBA_QA_MODEL`, else `MASTERBA_MODEL` |
| `standard` | `MASTERBA_MODEL` | `DEFAULT_MODEL` |
| `light` | `MASTERBA_LIGHT_MODEL` | `MASTERBA_TEST_MODEL`, else `MASTERBA_MODEL` |

Roles map to tiers as in section 4. An administrator may pin a role with `MASTERBA_IMPL_<ROLE>_MODEL` (for example `MASTERBA_IMPL_CODER_MODEL`). Any backend of `make_llm` works, including `claude-code:` (spec 42).

**Upgrade on failure.** When the coder fails the green step twice on the same slice, the next attempt uses the `strong` tier; the test writer gets the same rule for repeated red-gate failures. The upgrade is recorded in the run summary per slice, so the usage page shows where the expensive model was needed. Every call goes through `MeteredLLM`, so per-user limits (spec 23) count implementation tokens like any other stage.

## 6. The sandbox

Running generated code is the one new risk of this phase, so it is behind a Protocol with a fake:

```python
class Sandbox(Protocol):
    def run(self, workspace: Path, step: SandboxStep, limits: Limits) -> SandboxResult: ...
```

`SandboxResult` holds the exit code, the parsed JUnit XML or coverage JSON (never text the code printed), stdout/stderr as transcripts, and the duration. A timeout or a missing result file is `error`, never `passed`; a missing test is `skipped`.

`DockerSandbox` is the real one:

- **Images.** One per stack profile, `masterba-sandbox-<profile>:<hash of the profile folder>`, built by MasterBA from `stacks/<profile>/Dockerfile` the first time it is needed (`masterba sandbox build <profile>` builds it ahead). All allowed dependencies are baked in, so a run needs no package registry.
- **Isolation.** A fresh container per step: `--network none` for unit tests; for IT and ST an internal Docker network with only the app and a throw-away PostgreSQL container (no route out). Non-root user, `--cap-drop ALL`, `--security-opt no-new-privileges`, read-only root file system, the workspace copied in (never bind-mounted from the work tree), `--pids-limit 512`, CPU 2, memory 2 GB, wall clock 10 minutes per step (all in `Limits`, overridable by an administrator). No environment variable of MasterBA, no key, no `.masterba/`, no other project is ever visible inside.
- **Reaching Docker.** MasterBA itself runs in a container. The compose file gets an opt-in profile `sandbox` with a socket proxy service (`tecnativa/docker-socket-proxy`, or an equivalent) that allows only the container, image, network and exec calls the sandbox needs; the MasterBA service talks to the proxy, never to the raw socket. Without the profile, `masterba doctor` reports "sandbox unavailable" and `run impl` refuses to start with that message (no silent fallback that skips the tests). On a plain host install `DockerSandbox` uses the local Docker Engine directly.
- `FakeSandbox` returns scripted results, so the whole loop is tested without Docker; tests marked `sandbox` (like `live`) run the real one in the CI job `sandbox`.

### 6.1 As built (PR 44.2)

- `impl/docker_sandbox.py`: `DockerEngine` speaks the Engine API with httpx over the socket or `DOCKER_HOST=tcp://...`; `DockerSandbox.run` creates a volume and a container (`NetworkMode none`, `ReadonlyRootfs`, `/tmp` as tmpfs, `CapDrop ALL`, `no-new-privileges`, user 1000, CPU/memory/PID limits, `Env` only `CI=true`), copies the workspace in as a tar owned by user 1000 (no symlinks, no `node_modules`, `reports`, `dist`, at most 50 MB), waits with the wall-clock limit (a timeout kills the container and is `error`), reads the result files from the container as a tar in memory (never extracted to disk), then removes the container and the volume.
- Image tag `masterba-sandbox-<profile>:<12 hex of the stack folder>`, built on first use or with `masterba sandbox build <profile> [--rebuild]`. `MASTERBA_SANDBOX_CA_FILE` adds a CA certificate to the build context (`ca/extra.pem`) for a proxy that re-signs TLS; it is used only while installing dependencies.
- Inside the image, `masterba-step` links the baked-in `node_modules` into the workspace, sets `HOME=/tmp`, and points Vite's config cache at `/tmp`, because the root file system is read-only.
- Compose: profile `sandbox` adds `tecnativa/docker-socket-proxy` with only containers, images, volumes, build, ping, POST and DELETE allowed (networks, exec, info, swarm refused; `DISABLE_IPV6=1` for hosts without IPv6). Set `DOCKER_HOST=tcp://sandbox-proxy:2375` in `.env`. `masterba doctor` warns `sandbox` when Docker cannot be reached; `masterba sandbox check` checks it.
- `Network.INTERNAL` (IT and ST with PostgreSQL) was refused in this PR; PR 44.5a added it (section 6.2).
- Checked for real (`pytest -m sandbox`, also through the proxy): both scaffolds pass typecheck, lint, unit tests and coverage; a hostile step finds no network, no `/work`, `/app`, Docker socket or `/root` content, no `MASTERBA*`/`ANTHROPIC*`/`DOCKER*` variable, cannot write the root file system and does not run as root; `sleep 30` with a 3-second limit is a timeout.

### 6.2 As built (PR 44.5a): IT and ST in the sandbox

- **One network per step.** `test_it` and `test_st` (and any step with `Limits.network` internal) run on a new Docker network created with `Internal: true` (no route out), with a throwaway database container on it under the alias `db`: the profile's `[system] database_image` (default `postgres:17-alpine`), pulled if missing, data and run folders on tmpfs, `no-new-privileges`, all capabilities dropped except the five PostgreSQL's entrypoint needs (`CHOWN`, `SETUID`, `SETGID`, `FOWNER`, `DAC_OVERRIDE`), 1 GB of memory, 256 processes. The step container keeps every limit of section 6.1. Both containers, the network and the volume are removed after the step, whatever happens.
- **Environment.** The step gets `DATABASE_URL` (the profile's `[system] database_url` with a fresh random password), a random `JWT_SECRET`, `ADMIN_LOGIN_ID=admin` with a random `ADMIN_PASSWORD`, `FRONTEND_ORIGIN`, `APP_URL` and `VITE_API_URL`. Nothing of MasterBA's own environment.
- **Command.** `masterba-wait` (a small Node script baked into the image) waits up to 60 seconds for `db:5432`. For ST the profile's `[system] start` line then builds and starts the backend and the Vite dev server in the background (in a subshell, so a failed build stops the step), and `masterba-wait` waits up to 180 seconds for the `[system] ready` addresses (`127.0.0.1:3000`, `127.0.0.1:5173`). On a failure the end of `/tmp/*.log` (backend and frontend logs) is printed, so the coder sees it.
- **Images.** Both stack images now start `FROM mcr.microsoft.com/playwright:v1.66.0-noble`, which carries Chromium and its system libraries (the Playwright CDN and the Debian mirrors are not reachable from every build host). The FastAPI image adds Python 3.12 from Ubuntu with a virtual environment in `/opt/venv`. `e2e/node_modules` is baked in like the backend and frontend ones.
- **Compose.** The socket proxy now allows `NETWORKS`.
- Checked for real (`pytest -m sandbox`): IT and ST of both scaffolds pass (login through the API against PostgreSQL; login and logout through the screens in headless Chromium), under the same limits as the other steps.

## 7. Code gates

Deterministic checks between green and review, implemented in Python over the workspace (no model):

| Gate | Rule |
|---|---|
| Layers | Imports follow `profile.toml` `layers`; `domain` imports no framework, ORM or HTTP package. |
| Dependencies | Every import resolves to the workspace, the standard library or `allowed_dependencies`. |
| Trace header | Every production file has an `@trace` header whose refs exist; every test names a test case of its slice. |
| Tests untouched | The coder's patch changes no test file. |
| Secrets | The guardrail scanner of spec 30 finds no secret or personal data in any file. |
| Coverage | Line coverage of `domain` and `application` ≥ 80 % for the slice's files (the threshold is in `profile.toml`). |
| Size | No file over 400 lines; no function over 60 lines (refactor signal, advisory only). |

### 7.1 As built (PR 44.4)

`impl/code_gates.py` checks the files the slice touched (written by the test writer or the coder since the slice started), never the whole scaffold:

- **Imports** are read with Python's `ast` for `.py` files and with patterns (`import ... from`, `export ... from`, `require()`, `import()`) for TypeScript and JavaScript. A relative import resolves to a workspace path, an absolute Python import whose first name is in the profile's `[workspace] import_roots` (`app = "backend/app"`) too.
- **Layers**: an import from a checked layer into another checked layer must be in `may_import`; an import that leaves the workspace is refused. The `domain` layer may import no third-party package except `[workspace] domain_packages` (empty by default), only the standard library and the workspace.
- **Dependencies**: a package import must be the standard library (`sys.stdlib_module_names`, Node's built-in modules with or without `node:`) or in `allowed_dependencies`. Python distribution names are normalised (lower case, `-` to `_`, extras dropped) and `[workspace] import_names` maps the others (`pyjwt = ["jwt"]`).
- **Trace header**: a production source file (not a test, not empty) needs an `@trace` header in its first 5 lines with at least one design reference; every design reference must be one of the approved items, and a domain reference (`BC-01#aggregate.1`) must exist in the domain model. `@trace scaffold` is accepted only on a file that existed before the slice with that header. Each test file the slice wrote (`*.spec.ts`, `*.it-spec.ts`, `*.test.ts(x)`, `test_*.py`) must name a test case of the slice; this is checked in the red step, as the test writer's fault.
- **Tests untouched**: the hashes of the test files after red (or after an answer of the test writer) must not change before the gates run.
- **Secrets**: the detector of spec 30 runs over each touched file. A secret, a card number or a My Number fails the gate; an e-mail address, phone number or IPv4 address is an advisory (test data often has them).
- **Coverage**: the line coverage of each touched production file in `coverage_layers` must reach `coverage_min`, per file. A file the report does not list (a type-only file, which the runners do not instrument) is not counted; neither is a file that holds declarations only, that is, the report finds no function body and no branch in it (a repository interface next to its injection token, a `Protocol`), because there is no behaviour a unit test could reach (finding of the reference project, 2026-12-24: the scaffold's own pattern `export const X_REPOSITORY = Symbol(...)` beside the interface counted as 0 % and cost a coder and a test writer call); a missing or unreadable report fails the gate.
- **Size** (advisory): a file over 400 lines, a Python function over 60 lines (from `ast`), a TypeScript function or method over 60 lines (brace matching from its first line).

## 8. Dashboard

All UI text is Japanese by default (English through the i18n table). A new stage tab **実装** in the project workspace:

- **Stack picker** (before the first run): cards for the profiles of section 3 with their options; the choice is saved to `code/stack.json`. The start button is disabled until the `detail` review is approved, with the reason shown.
- **Run view**: the slice list with each slice's state (red / green / review / done / escalated), attempts, the model tier used, and tokens; the same run controls as other stages (resume with more rounds or budget).
- **Code browser**: the explorer of spec 26 over `workspace/`, with syntax highlighting, per-file trace refs (click to open the design item) and the diff of each slice.
- **Reports**: test results per level (UT / IT / ST) with pass, fail, skipped; coverage per layer; the domain model diagram; the trace matrix requirement → design item → code unit → test case → result.
- **Download**: a zip of `workspace/` and the reports, built on request.

The API adds `POST /api/projects/{id}/stages/impl` (start or resume), `GET /api/projects/{id}/code/stack|tree|file|report|zip`, `PUT /api/projects/{id}/code/stack`. Every route calls the same library functions as the CLI and checks project access (spec 23).

### 8.1 As built (PR 44.6)

All routes are under `/api/projects/{id}`, in `api/routes_code.py` (included before the generic stage route, so `stages/impl/run` is not taken as a document stage). Viewers read; approvers start runs and choose the stack, as for the document stages.

| Route | Role | What it does |
|---|---|---|
| `GET code/stack` | viewer | The profiles (id, title, description, languages, options with their values), the saved choice, whether it is locked (the project already has code), and the start state: `can_start` with a `reason` (detail phase in review or missing documents, code already generated, sandbox unavailable) |
| `PUT code/stack` | approver | Saves `code/stack.json` (checked by `StackProfile.resolve`) and commits it (`code(P): choose stack ...`); 409 once the project has code |
| `POST stages/impl/run` | approver | Starts or resumes (`resume`: an escalated `CODE` run) the run as a job, with the same checks as the document stages (one job per project, review gate, token quota, model configured) plus the sandbox: 503 with the reason when Docker cannot be reached |
| `GET code/runs` | viewer | The `CODE` runs, newest first: status, escalations, tokens, and per slice its state (`done`, `escalated`, `pending`) and, for a slice the checkpoint holds (a finished one), attempts, review rounds, questions, gate failures, upgraded roles and advisories |
| `GET code/tree` | viewer | The workspace files with size and, for an indexed file, its code unit (`CODE-####`, kind, layer, design refs, test ids) |
| `GET code/file?path=` | viewer | A file's text (cut at 300,000 characters; the path is checked like the agents' writes, no symlinks) with its code unit |
| `GET code/slice-diff?run=&slice=` | viewer | The patch of a slice's checkpoint commit, from git (cut at 200,000 characters) |
| `GET code/domain-model` | viewer | `domain-model.md` (the Mermaid class diagram) and the model |
| `GET code/report?run=` | viewer | The `CodeReport` of section 9 (the latest run by default) |
| `GET code/report.xlsx?run=` | viewer | The Excel report of section 9.1 |
| `GET code/zip` | viewer | A zip of `workspace/`, `reports/` and `domain-model.md`, built in memory with fixed timestamps (at most 100 MB) |

The server's sandbox comes from `Settings.sandbox_factory` (tests inject a `FakeSandbox`); without it, `DockerSandbox` over the local Docker Engine or `DOCKER_HOST`, with the image built on first use inside the job. `GET code/stack` pings Docker (and reports "sandbox unavailable" with the reason) but never builds an image.

The web app gets a project tab **実装** (`views/code.js`), Japanese by default:

- **Stack picker**: one card per profile with its options; saved with `PUT code/stack`; shown read-only once the project has code. The start button is disabled with the reason from `can_start`.
- **Run**: a start or resume button, the job panel while it runs (polled like the stage jobs), and a table of the slices with state, attempts, review rounds, questions and the roles that moved to the strong tier. The per-slice token count of the first plan is not kept; tokens are per role and model in the report.
- **Code browser**: the file list grouped by folder, the file text, the design items it traces to (links to the document), its test case ids, and the diff of a slice.
- **Reports**: tests per level, coverage per layer and per context against the minimum, the domain model, the trace matrix with the code and result columns, and links to the zip and the Excel report.

## 9. Reports

`code/reports/RUN-####.json`, rendered in the dashboard and exported as an Excel register (`export code-report`, print-ready as spec 28) named 製造・単体テスト結果報告書:

- per test case: id, level, result, duration, the test file and the code units it covers;
- coverage per layer and per bounded context;
- per slice: attempts, upgrades, review issues raised and fixed;
- gate results;
- tokens per role and model.

### 9.1 As built (PR 44.5b)

- **What the run records.** Every `test_unit`, `test_it` and `test_st` run the loop makes stores the result of each test case it names (the worst result of the case's tests, and their summed duration); every `coverage` run replaces the coverage per file. The latest values are the ones of the final code, since every later step runs on it. They are kept in the run checkpoint (`results`, `coverage`, `tokens_by_role`), so a resumed run keeps them. Tokens are counted per role (architect, test writer, coder, reviewer, e2e writer) and per model.
- **`code/reports/RUN-####.json`** (`CodeReport`, schema in `schemas/`), written and committed with the code when a run reaches `done` (an escalated run writes none):
  - per test case: level, result (`passed`, `failed`, `error`, `skipped`, or `not_run` when no run named it), duration, its slice, its test files (from the code index) and the production code units implementing a design item above it;
  - totals per level;
  - line coverage per layer and per bounded context (the mean of the files' line coverage), and per file, with the stack's minimum;
  - per slice: attempts, upgrades, review rounds, questions, gate failures, advisories;
  - the system step's stats; tokens per role and per model;
  - the RTM rows: requirements, design items, code units, test case and result. Requirements and design items are the case's ancestors in the trace graph (plus what it verifies).
- **Results in the test specifications.** After the final commit, each of `TEST_UT`, `TEST_IT` and `TEST_ST` that has a recorded case gets a new version with `last_result`, `run_id` and `run_at` on those cases; the status of the previous version is kept, and the diff classifies the change as `result_only`, so it never starts propagation. `masterba run impl` renders those versions (Excel and Markdown) like any document version.
- **RTM.** `GET /api/projects/{id}/trace/rtm/{req}` gains `code` and `results`, keyed by the test case that ends each path: the active production code units implementing a design item of the path, and the case's last result (`not_run` without one). The dashboard shows them in PR 44.6.
- **Excel.** `masterba export code-report --project P [--run RUN-####]` writes 製造・単体テスト結果報告書 (`rendering/code_report.py`), byte-deterministic and print-ready, with the sheets 概要 (run, stack, totals per level, coverage of the domain and application layers against the minimum), テスト結果, カバレッジ, スライス, トレーサビリティ and トークン. Without `--run` it uses the latest report.

## 10. Change management

The impact walk of spec 07 follows `implements` and `tests` one hop further, so a DR lists the code units and tests it affects. After the DR's documents are propagated, `run impl --resume-from-dr DR-0007` re-runs only the slices whose design items or test cases changed: the test writer updates their tests first (red), then the coder (green), then review. Slices not affected keep their code; all tests run in the green step, so a regression elsewhere is caught.

### 10.1 As built (PR 44.7)

- **Impact walk.** `build_graph` derives two kinds of edge from `code/index.json` (not stored in `trace-links`, so the RTM paths do not change): `<design item> -> CODE-####` (`implements`) for an active source unit that cites the item, and `<test case item> -> CODE-####` (`tests`) for an active test unit that names the case. A DR's impact therefore lists the code units and test files it reaches, one hop below the design items and test cases; the affected documents are unchanged.
- **Kept in git.** The first run commits `code/slice-plan.json` next to the domain model, and every `done` run commits `code/baseline.json` (`run_id` and the document versions the code was built from). The checkpoint under `runs/` is not tracked, so the baseline cannot live there.
- **The change set** (`impl/changes.py`). Each input document (basic and detail design, UT, IT and ST specifications) is compared, by `diff_documents`, with the version in `code/baseline.json`. Changes classified `result_only` or `reworded_only` are ignored. What remains is the set of modified or removed item references, the added ones, and the test case ids among them. A slice is **affected** when one of its design items or test cases is in the changed set. An added test case joins the slice whose design items it verifies; an added design item or test case that no slice can take is **uncovered**.
  - *Who takes an added item* (2026-12-26, car booking project: a DR with one new field was refused because of TC-IT-0054, TC-ST-0035 and TC-ST-0036). A slice holds detail items and screens, but a case may verify an entity of the Basic Design or an SRS item. So when no slice holds what an added IT or UT case verifies, or what an added detail item refines, the design items that realize or refine it are followed down (at most three links, the walk the early IT and ST use) and the last affected slice reached takes it, else the last slice reached. An added item of the Basic Design is followed down in the same way. What this walk does not reach is still uncovered.
  - *An added ST case belongs to no slice*, as in the plan of a first run (section 4.1), and is never uncovered. The end-to-end writer writes it with the slices it belongs to, or in the system step. A DR that only adds ST cases runs the system step alone.
- **`masterba run impl --project P --resume-from-dr DR-0007`** (and `POST stages/impl/run` with `from_dr`) needs code, a `propagated` DR and no uncovered item (the architect does not re-plan in this PR: the run is refused and names the items; they need a new project run). It opens a new `CODE` run whose trigger is the DR id, loads the domain model and the slice plan from `code/`, marks every unaffected slice done, and runs the affected ones in plan order:
  1. If a test case of the slice changed, the test writer updates only those tests (the brief lists them and what changed in the design, old and new text); the red run must fail for the changed UT cases and may pass for the others. If no test case changed, the red step is skipped.
  2. The coder works against the whole unit suite (every UT case of every slice must pass), then the gates and the review rounds run as in section 4.
  3. The slice is checkpointed (`checkpoint RUN-#### SL-##`). A DR run that escalates resumes with `--resume` like any run (the DR id is the run's trigger).
  After the last slice the system step runs IT and ST again in full; then the index keeps its ids (`assign_code_units`), a new report is written, the test results go into new test specification versions, and `code/slice-plan.json` and `code/baseline.json` are committed with the code (`code(P): change RUN-#### for DR-####`).
- **Nothing to re-run.** When the changed set touches no slice (a DR on a requirement that changed no design item the code uses), the command stops with `nothing to re-run` and writes no run.
- **API and UI.** `GET code/changes` lists the propagated DRs not yet applied (a DR applies once a run with that trigger is `done`) with their change plan (affected slices, uncovered items); `POST stages/impl/run` accepts `from_dr`; the 実装 tab shows the list and a button per DR.
- **Live run.** The live run of `timesheet_ja.md` on one stack is measured like spec 38 section 6 and recorded in `docs/live-runs/` (a Markdown file per run).

### 10.2 Fixes from the first live run (PR 44.8)

The first live run on a copy of PRJ-001 stopped at slice SL-01 because the loop could not recover from a lint error in a test file. Four rules close that gap (the third came from the second live attempt):

- **A test answer must carry its files or say the tests stay.** When the test writer answers a coder question, an answer with no `files` and no `delete` must start its `note` with `KEEP`. Otherwise the loop asks once more, naming the missing files; if the second answer is still empty, the coder is told the tests stay as they are. The prompt says so.
- **Resume starts from the last checkpoint.** A run that escalated in the middle of a slice leaves that slice's half-written code in the workspace; on `--resume` the red step would then see tests that already pass and could never be valid. `run_impl` therefore restores `code/workspace/` to its last commit (the last `checkpoint RUN-#### SL-##`, or the domain model commit) and removes untracked files there before the slice is run again. Generated folders that git ignores (dependencies, build output) are kept.
- **Lint configuration is the scaffold's.** The protected list names `*/eslint.config.*` (any extension), because a coder that may not edit `eslint.config.mjs` otherwise adds an `eslint.config.js`, which ESLint reads first, to switch rules off. On `--resume`, after the workspace is restored, every `*/eslint.config.*` file of the workspace is replaced by the scaffold's current ones and any other is removed, so a run started before a scaffold fix gets the fix, and a config an agent added earlier is dropped. The refresh is committed as `refresh lint configuration RUN-####`, before the slice runs again.
- **Tolerant answers.** `files` and `delete` given as a JSON string (a list written as text) are parsed before the schema check.
- **Lint of test files.** The nestjs-react scaffold relaxes `@typescript-eslint/no-explicit-any` and `@typescript-eslint/no-unused-vars` (to `warn`) for `*.spec.ts`, `*.it-spec.ts`, `*.test.ts(x)` and `test/**` in backend and frontend, because test doubles often need a cast and the coder may not edit tests, so a leftover variable in a test must not stop a slice. Production code keeps both rules as `error`.

### 10.3 A DR applied to a run that escalated (PR 44.11)

The first live run showed a gap: a run that escalated because the design lacked something (a catalogue of role codes) could not continue after the DR that added it. `--resume` refuses because its inputs changed, `--resume-from-dr` needed a finished run, and a new run is refused because the project already has code.

- **`--resume-from-dr DR-####` finds the stopped run.** When the project has no `code/baseline.json` (no run has finished), the command uses the newest `CODE` run that escalated and has a checkpoint; with none it stops with the old message. It reopens that run (same run id, same checkpoint) instead of opening a new one.
- **Baseline.** The documents the stopped run started from are the checkpoint's `upstream`; the change set and the affected slices are computed against them exactly as in section 10.1, with the slice plan of the checkpoint. The reopened run records the new document versions as its inputs, so a later plain `--resume` works.
- **What runs.** Slices the run finished and the DR does not affect stay done. Affected slices that were done run again as in 10.1 (only changed unit cases must be red, a "What changed" block in the briefs). Slices the run had not finished run as in an ordinary run (a full red). The half-written code of the stopped slice is dropped by the restore of section 10.2.
- **Kept in the checkpoint.** `ImplProgress` gains `change` (the DR id, the slices that run again, the changed test cases and the notes), so a plain `--resume` of this run keeps treating those slices as DR re-runs.
- **Tokens.** A reopened run counts the tokens of the stopped attempts too (the larger of the checkpoint's and the summary's total), so `tokens_used` no longer drops after a resume.
- **Done.** The finished run commits `change RUN-#### for DR-#### (...)` and writes `code/baseline.json` like any run. `GET code/changes` and `POST stages/impl/run` accept the same DR in this state. A DR that adds items no slice can take is refused as before.

### 10.4 Test writer tier and test-only failures (PR 44.12)

The live run on a copy of PRJ-001 (11 of 17 slices, `docs/live-runs/2026-12-12-impl-timesheet-ja.md`) showed that a light-tier test writer was the main cost: it used about 61% of the tokens of the DR run, and 6 of 11 slices had to move it to the strong tier. Tests drive the coder, so a wrong test costs the whole slice. Two rules follow.

- **The test writer is a standard-tier role** (the `e2e-writer` stays light). `MASTERBA_IMPL_TEST_WRITER_MODEL` still pins it.
- **A failure that lies only in test files goes back to the test writer.** When the type check or the lint step of the green loop fails and every file named in its output is a test file (the `test` layer of the profile), the loop asks the test writer to correct those files, as it answers a coder question (same rules: it may only write test files, every test case must keep its test, and a note starting with `KEEP` means the tests stay). The step then runs again in the same attempt, so the coder does not spend an attempt on errors it may not fix. This happens at most 3 times per slice; after that, or when the test writer changes nothing, the failure goes to the coder as before.

### 10.5 The API of the slices a slice builds on (PR 44.13)

The second live attempt stopped at SL-12 with the same review finding three times. The design item asks to write a view of one's own data to the operation log; the coder never saw the class or the method signature of the logging service, because that service belongs to a slice listed in `depends_on` and to another bounded context, and the brief only showed the files of the slice's own contexts. It guessed method names and cast through `unknown`, then fell back to a console logger. The test writer's invented APIs (SL-04, SL-12) have the same cause.

- **The brief shows the production code of every slice it builds on.** For the slices in `depends_on`, followed transitively, the brief of the test writer and of the coder adds the production files of their bounded contexts (backend layers and frontend folders, not their tests) to the files shown. They come after the slice's own files, so the size limit of the file block drops them first, and the "not shown" line names what was left out.
- **The brief says why.** A line above the file block tells the agent that these modules exist already, that it must call them by the names they export, and that it may not invent another signature.
- **Nothing else changes.** The reviewer and the system step keep their own file selection.

### 10.6 Review rules known before the first line, and swept in one review (PR 44.14)

The third live attempt finished 16 of 17 slices and stopped at SL-17 (several aggregates, one transaction). The reviewer blocked three rounds in a row, each time on a rule placed in the wrong layer (DDD-01, DDD-04), and the coder fixed what was named and met the next finding of the same kind in the next round. The coder learns the rules only through the findings, one round late.

- **The coder sees the blocking checklist entries up front.** Its system prompt lists every blocking check of the review checklists (id and text) under "What the reviewer will check", with the instruction to satisfy them in the first answer: business rules in the domain layer, nothing in the design left out, nothing the design does not ask for. The entries are the ones the reviewer uses, so the two cannot drift apart.
- **The reviewer sweeps.** Its prompt adds a rule: when one file breaks an entry, look for the same kind of break in every file of the diff and report each occurrence in this review, so that the coder can fix them in one round. Two findings that need the same change may be one issue that names every path.
- **Nothing else changes.** The round limit, the stall rule and the late-blocker rule of section 4.5 stay as they are.

### 10.7 The system step survives a long wait and keeps its fixes (PR 44.15)

The third live attempt reached 17 of 17 slices and then crashed twice in the system step. The Docker socket proxy (haproxy) cuts a request after 600 seconds; the sandbox waited for a container with one `POST /containers/<id>/wait` as long as the step's wall limit, so a step that ran past 10 minutes ended in `SandboxUnavailableError`, which stopped the whole run with exit code 1 instead of escalating. Each resume then ran the system step again from the start, because the coder's fixes of the first attempt were in the workspace but not in a commit, and the restore of section 10.2 dropped them.

- **The wait is polled.** `DockerEngine.wait` asks the engine in turns of at most 60 seconds and repeats until the container has exited or the wall limit is reached, so no single request is long enough for a proxy to cut. The result is unchanged: the exit code, or `None` after the wall limit.
- **A lost Docker is an escalation.** In the system step, a `SandboxUnavailableError` stops the step like any other blocker: the run escalates with the message, and `--resume` can continue it. The slice steps are unchanged.
- **Fixes of the system step are kept.** When the system step escalates, the files the coder changed are committed as `system fixes in progress RUN-####` (the commit is not a checkpoint), so the restore of 10.2 keeps them and the next resume starts the system step from the fixed code. The step's attempts count (`fix_attempts`) is saved with the run as before.

### 10.8 Tests that are wrong in the system step (PR 44.16)

The system step of the third live attempt ended with IT 22 of 30 and no ST run. Three causes lay in the harness:

- **The dependency gate read a string as an import.** The pattern for a bare `import 'x'` also matched `.endsWith('/migration/import') && r.request()` in an e2e test, reported `") && r"` as a package that is not allowed, and failed four times on a file the coder may not change. A bare import counts only at the start of a statement (the start of a line or after `;`).
- **Wrong IT tests could not be fixed.** The coder asked four times about integration tests that disagree with the design (roles that are not the ones of the design, a helper that inserts the same key twice, an entity missing from the test data source), and the answer was always "the tests of IT cases are fixed since their slice". Questions about IT cases now go to the test writer, with the brief of the slice that owns the case, under the rules of section 10.2 (it may only write test files, every case of the slice keeps its test, a note starting with `KEEP` means the tests stay). They count against the system step's question limit.
- **JSON text with raw line breaks is read.** The e2e writer returned `files` as JSON text whose file contents held real line breaks, which a strict JSON reader refuses; the text is now read with control characters allowed (the tolerant answers of section 10.2).
- **The e2e writer is a standard-tier role**, like the test writer (`MASTERBA_IMPL_E2E_WRITER_MODEL` still pins it): a light-tier model needed the strong tier for the ST tests.

### 10.9 Screens belong to a slice (PR 44.17)

The system step of the third live attempt ran 49 ST cases against a frontend of five files: a login page, the import page, `App`, the API client and `main`. The ST cases work on the screens of the Basic Design (employee registration, search, departments, and so on), but the gate of section 4.1 only asks for the Detail Design items of kind module, processing step and API (Detail Design has no `screen` kind, so the sentence of section 4.1 about screens was never checked). The architect planned backend slices, the coder had no reason to build a screen, and the system step cannot build fifteen screens in four fix attempts.

- **The gate covers the screens.** When the stack option `frontend` is not `none`, every active Basic Design item of kind `screen` is in exactly one slice's `design_refs`, or in `left_out` with a reason (for example the login screen the scaffold already has). A screen in two slices, or in a slice and in `left_out`, is refused like any other item. `left_out` may name a Detail Design item or a Basic Design screen.
- **The architect is told.** Rule 5 of its prompt gains the screens: the slice that owns an API or use case owns the screens that call it, so the screen is built with the API it needs (the API of an earlier slice comes through `depends_on`).
- **The brief says what to build.** A slice whose design items include a screen gets a line in its brief: build the screen as a React component in the context's frontend folder, register it in `App`, add its API client method, and write the unit test of the screen in red like any other (Vitest, section 4.6). The screen's labels are the Japanese texts of the design item.
- **Existing runs.** A project that already has code is not re-planned (section 10.1): a screen added to the gate afterwards is uncovered there and needs a new project run. The change affects new runs only.

### 10.10 The brief shows the files the slice must change, and a missing test goes to the test writer (PR 44.18)

The fourth live attempt (a new copy of PRJ-001, with screens in the plan) stopped at SL-09, the first slice that adds a screen to a frontend of several contexts. The coder could not see `App.tsx` and `api/client.ts` because `files_view` fills its 120,000 characters in path order and the backend files of the context came first (the answer said "not shown, over the size limit"); it patched the client through the prototype and the reviewer rightly refused. A second loop came from two rules pulling in opposite directions: the reviewer asked for the view scope in the domain layer, the coverage gate then found it uncovered (the tests used a fake), and the coder, who may not edit tests, moved the class back to infrastructure.

- **Order of the file contents.** The brief lists, first, the files named by the caller (the slice's own test files), then the frontend files at the root of `frontend_root` and the shared folders (`App`, the API client, `main`), then the production files of the slice's contexts and of the slices it builds on, and the test files of the contexts last. The size limit therefore drops old test files before it drops the files the coder must edit.
- **Coverage goes to the test writer.** When the only problems of the code gates are line coverage under the minimum, the test writer is asked (a counted-free question, bounded by `MAX_TEST_FIXES`) to add unit tests for the uncovered paths; the coder then gets the gate text and the answer. The coder still may not edit tests (section 4.4).
- **Existing runs.** A resume uses the new briefs and the new routing at once; nothing in the stored plan changes.

### 10.11 Shared helpers in the end-to-end tests, and the Playwright output comes last (PR 44.19)

The system step of the fourth live attempt (15 of 15 slices built) ran no ST case at all. The end-to-end writer put the code several tests share in `e2e/tests/support.e2e.ts` because it was only allowed to write `*.e2e.ts` files; Playwright's `testMatch` is `**/*.e2e.ts`, so it treated the helper as a test file and refused every test that imports it ("should not import test file", 0 tests). The agents could not see why: the step prints the Playwright output first and then the tail of the server logs, and the cut of section 6 keeps the end of the output.

- **Helpers are allowed.** The end-to-end writer may write any `.ts` file under the end-to-end folder. A file whose name ends in `.e2e.ts` is a test (the scaffold's `testMatch`); any other name, such as `support.ts`, is a helper that tests import. The rule is in its prompt and in the conventions of both stacks.
- **The runner output comes last.** In the IT and ST steps the command's own output is written to a file and printed after the server logs, so the cut keeps the runner's message (a missing test, a refused import) and drops the old server log lines.
- **Not covered.** Data the tests need that no screen or API can create (an employee or a department head account, when the Basic Design has no screen for it) is a design gap, not a harness one; it is a DR or a seed on the project, and the writer's `fixme` reasons name it.

### 10.12 Integration tests that do not share a database, a question quota per resume, and fixes that break unit tests are undone (PR 44.19)

After the helper fix of section 10.11 the same run showed three more causes for the integration tests that stayed red (15 of 30):

- **Each IT file starts on an empty database.** The IT files run in one process against one throw-away PostgreSQL; a file that fills a table to its limit (500 departments, for a limit test) made every later file fail with a 409. The scaffold of `nestjs-react` gains a Jest `setupFilesAfterEnv` file for the `it` project (`backend/test/support/reset-database.ts`) that drops and re-creates the `public` schema before each test file; the app's own `synchronize` creates the tables again when the file starts the application, and each file seeds what it needs (the scaffold's login test does). `[workspace] refresh` in the profile lists scaffold files that a resume copies over the workspace's (the Jest config and this file), so a project that already has code gets them too. The `fastapi-react` stack is not changed in this PR.
- **The question quota is per resume.** `MAX_QUESTIONS` of the system step is counted from the start of every `run_system`, not carried across resumes: a stopped run asks the test writer again when it is resumed.
- **A fix that breaks a unit test is undone.** In the system step, when the coder's change leaves a unit test of a finished slice not passing, the files it changed are restored before the next attempt (the coder gets the failing cases and a note that the change was undone). A stopped run therefore never keeps a fix that is worse for the unit tests than the one before.

### 10.13 The coder of the system step sees the code to change (PR 44.20)

After the fixes of 10.11 and 10.12 the system step ran (IT 20 of 30, ST 12 of 49) but the coder left no change in four attempts. Its brief listed the test files of every failing case first and `files_view` stopped at 120,000 characters, so only 23 backend source files were shown and 93, among them the controllers and modules to change, were dropped; the coder refused to change code it could not see. The ST files also ran in parallel against one database, which made departments with the same code collide.

- **Production code first.** The brief of a fix attempt lists the production files of the slices that own the failing cases (backend and frontend) before the test files of the failing cases; the size limit drops test files first.
- **A small group per attempt.** A fix attempt names the failing cases of at most `SYSTEM_FOCUS` (2) slices, in plan order, plus the failing cases no slice owns; the others come in later attempts. The attempt counter and the end condition are unchanged.
- **One worker for ST.** The scaffold's Playwright configuration sets `workers: 1` and `fullyParallel: false` (the tests share one database), and the profiles' `[workspace] refresh` copies it onto an existing workspace on resume.
- **Unit tests that already fail.** The undo rule of 10.12 compares with the unit tests that passed before the attempt, not with all of them: a run that was stopped with unit tests red (a coder fix of an earlier resume was kept) would otherwise undo every later fix, because the unit step could never pass. At the start of a fix attempt the unit cases that do not pass in the latest results are named to the coder first (their slices' files come first in the brief) and stay in the list of failing cases, so the step ends only when they pass too. A change is undone only when it makes a unit case fail that passed before (or the step fails with no case result, such as a compile error), and the coder is told "your change was undone" only when files were restored.
- **The ST tests are kept on a resume.** The end-to-end writer runs again only when an ST case has no test named after it or there are no end-to-end files; a resume no longer rewrites a suite that is still valid (the number of passing cases no longer changes because the tests changed).
- **Not covered.** Cases that need what the Basic Design does not give (an API to create accounts, a key the environment does not set) stay failing: they are a DR or a seed on the project.

### 10.14 A masked secret is never written into the code (PR 44.21)

Spec 30 hides secrets from the model: a password in a file the brief shows becomes `⟦SECRET-1⟧`, and the answer is not unmasked for secrets (only personal data and terms come back). An agent that returns a whole file therefore wrote the placeholder to disk: in the fifth live attempt `e2e/tests/support.ts` held `USER_PASSWORD = '⟦SECRET-1⟧'` after a rewrite, the account API answered 400 and the ST cases that need an account kept failing.

- **The change is refused.** `change_problems` (all write roles) refuses a file whose content contains a masking token of the form `⟦SECRET-n⟧`, with a message that says the placeholder stands for a secret the agent cannot see, that it must not write it, and that a test uses a value of its own or `process.env.<NAME>`. The agent gets this as feedback like any other refused change, so the file is not written.
- **A suite that holds a token is rewritten.** The system step keeps a valid ST suite on a resume (10.13), but not one with a placeholder in it: the end-to-end writer runs again.
- **Not covered.** Tokens for personal data and terms (`⟦PII-n⟧`, `⟦TERM-n⟧`) come back through the unmask step as before.

### 10.15 Placeholders come back, the fix attempts rotate, and a red unit case comes with its output (PR 44.21)

Findings of the sixth live attempt:

- **A placeholder with a digit in its label was never restored.** `Masker.unmask` matched `⟦LABEL-n⟧` with `[A-Z_]+`, but the labels of `ipv4` and `ipv6` contain a digit, so `http://127.0.0.1` came back as `http://⟦IPV4-5⟧` in a test file and three IT cases failed on a host name. The pattern accepts digits in the label (`[A-Z0-9_]+`). Spec 30 section 2 is unchanged: only secrets stay as placeholders.
- **The fix attempts rotate over the slices.** The group of at most `SYSTEM_FOCUS` slices of 10.13 starts at the first slice with a failing case, and each later attempt of the same resume takes the next group, wrapping at the end, so the slices of the last contexts (organisation, migration) are reached before the attempts run out.
- **A red unit case comes with its output.** When unit cases are not passing at the start of a fix attempt, the unit step is run once and its failure text (cut) goes into the brief with the cases, so the coder sees what is wrong, not only the case names.
- **Type errors inside the test files go back to the test writer.** In a fix attempt of the system step, when the type check or the lint fails and names only test files (as in 10.4), the test writer of the slice that owns the case is asked to correct the file, outside the question quota (`MAX_TEST_FIXES` per run of the step), and the step is run again once. A test file with a wrong type no longer blocks every later attempt of the coder, who may not edit tests.

### 10.16 The system step sees every context and the decisions in force (PR 44.22)

Findings of the seventh live attempt (RUN-0025 after PR 44.21: UT green, IT 30/30, ST 26/49):

- **The rotation of 10.15 had nothing to rotate over.** `owners` holds only the slices that own a failing case; when the last red IT case belongs to one slice, every attempt shows that slice, and its context (60 files) fills the 120,000 characters of the brief. The coder reported "the files I need are not shown" in three attempts of four, and the causes in `organization/`, `migration/`, `self-service/` and `access-control/` stayed out of sight. The system brief now gives each context a share of the size limit (`CONTEXT_BUDGET`, 25,000 characters of production files; the largest files of a context that do not fit are left out first and named) and, after the focus contexts, the frontend and the tests, adds the production files of every other context of the plan within the same shares.
- **The decisions in force reach every agent.** The coder and the e2e writer wanted to drop the duplicate-name check of DR-0055 because the brief carried no text of it. The briefs of the slice, the system step and the e2e writer gain a block "Decisions in force": every approved or propagated Decision Record with its decision text (each cut to 400 characters, at most 8,000 in all), under the line that a decision wins over the Basic Design when the two differ.
- **A scope lookup that finds no account data returns nothing.** The coder made TC-IT-0018 pass by falling back to the login name and to any six-digit value of the account row as the employee number, so a department head without an employee id saw other people's records. SEC-06 (blocking) in `impl-security.toml` and the conventions of both stacks say that an authorisation or scope lookup uses only the identity the design names, returns an empty result when it is missing, never widens access to make a test pass, and never swallows an error with an empty `catch`.

### 10.17 The coder is shown the code of the failing cases (PR 44.23)

Findings of the eighth live attempt (RUN-0025 after PR 44.22: IT went back to 28/30, ST stayed 26/49):

- **An ST case had no owner slice, so no production file was shown.** Only unit and integration cases are listed in the `test_ids` of a slice, so a failing ST case gave an empty focus and the brief opened with the frontend. A failing case without an owner takes the slices whose design items it verifies (a design reference of the slice, or an item the slice's detail items refine).
- **The order of the brief follows where system failures live.** Production files of the focus contexts (interface, then infrastructure, then application, then domain; `.gitkeep` and other junk left out), then the failing tests, then the production files of the other contexts, and the whole frontend last. The size limit now drops the least useful files first.
- **The decisions block keeps the latest decisions.** The block lists the newest decision first, each cut to 240 characters, up to 30,000 characters, so DR-0129 is not left out by an older one.

### 10.18 The owners of a case follow the trace links (PR 44.24)

Findings of the dry run of the PR 44.23 brief on the copy (no model call):

- **An ST case verifies a requirement, not a design item.** `TC-ST-0016` verifies an SRS item, while slices point to Basic Design and Detail Design items, so the match of 10.17 found nothing and a run with only ST cases red got an empty focus again. The owners of a case are found through the trace links the documents carry: a Basic Design item `realizes` requirements, a Detail Design item `refines` Basic Design items. A slice owns a case when one of its design items is reached from what the case verifies, up to three links away. `ImplContext.links` holds those links (item to the references it realizes or refines).
- **Placeholder files do not take room.** Any file named `.gitkeep` or another dot file is left out of the system brief.
- **The shares of the contexts differ.** A focus context takes 40,000 characters of the brief and every other context 15,000, so the file that holds the CSV headings of a context is not cut by an earlier large file.

### 10.19 One group of failing cases per attempt, kept across resumes (PR 44.25)

Findings of the second dry run (the PR 44.24 brief, 26 cases not passing):

- **The rotation walked the slices of all failing cases at once.** Each case now reached its slice, but together they reached all 15 slices, and two slices per attempt took four attempts to get to the eighth. The slices of the last contexts (self-service, migration) were never shown, and the counter started again at 1 on every resume.
- **The rotation follows the failing cases, grouped by the test file that holds them.** An attempt takes one group of failing cases (all the cases of one test file; cases in no file form the last group), names them, and shows the slices that own most of them (at most `SYSTEM_FOCUS`, found through the trace links of 10.18; a tie keeps the plan order). The next attempt takes the next group, wrapping at the end.
- **The position is part of the saved progress.** `SystemStats.rotation` counts the fix attempts of the whole system step, is written with the checkpoint and read on a resume, so a new resume goes on with the next group instead of the first.
- **A failing ST group goes to the e2e writer first.** The e2e writer built the CSV files of the migration cases from the Basic Design, with other column titles than the app, and the coder may ask only two questions per resume. When the group of an attempt holds ST cases, the e2e writer is asked once, before the coder, outside the question quota. Its brief carries the production files of the focus contexts and the failure of the case. The question says that when the test and the app disagree on a title, a format or a value the design does not fix, the app is right and the test is corrected. The coder then works from the same failure.


### 10.20 A guard is not widened and an account operation cannot grant a higher role (PR 44.26)

Finding of the Kiro round of RUN-0025 after the first autonomous decision (DR-0130 tied accounts to employees and the coder removed the login-name fallback): to make the tests that now sent no employee number pass, the coder let the guard of the HR administrator functions accept the HR staff role as well. That guard also protects `POST /access-control/users`, which accepts any role, so an HR staff account could create a system administrator. No design item, test or gate named it.

- **SEC-07 (blocking, keeps blocking).** The roles a guard or permission list admits are the ones the design names for the functions it protects; a change that adds a role to a guard that protects other functions too is refused unless the design names it for all of them (split the guard per function instead). An operation that creates or changes accounts or roles never lets a caller grant a role above its own, and never creates the top administrator role through the API. `impl-security.toml` and the Authorisation section of both stacks' conventions say so; the reviewer sweeps every file for the same kind of break (10.6).
- This is general: it names no project, role or route.


### 10.21 The coder sees the files an error names, and their neighbours (PR 44.27)

Finding of the Kiro round of RUN-0025 (slice SL-18): the type error was in a 9 KB module that every one of four coder requests listed as "not shown, over the size limit". `files_view` shows at most 120,000 characters and drops the files that rank last in `_show_rank`; 147 files were cut. Without the file the coder wrote two new modules around it and guessed the factory's types, and the reviewer blocked that twice.

- In every coder attempt of a slice, the files that the feedback names (a type check, a lint or test output, a gate problem, a review blocker; `_failing_files`) go first in the brief, ahead of the slice's own test files. After them come at most eight production files next to those: the files that import a named file and the files a named file imports (relative imports of TypeScript and Python, resolved in the workspace, tests left out).
- General: it reads paths and imports only, so it needs no knowledge of a project or a stack.

### 10.22 A red that fails to load the new tests is a red (PR 44.28)

Finding of RUN-0025 (slice SL-18): the test writer's new file imported a module that does not exist yet, so it did not compile and produced no per-case results. The same `TC-UT` ids also appear in older test files of the project, which passed, so the red check said "already passes" four times and the slice stopped.

- A new test file counts as **failed to load** when a line of the runner output names it and matches a load failure (`error TS\d+`, `Cannot find module`, `ModuleNotFoundError`, `ImportError`, `Test suite failed to run`).
- A `TC-UT` id named in a file that failed to load is not checked for "already passes": a pass for that id comes from an older file. A syntax error stays a refusal, as before.
- General: it reads runner output and file names only, so it needs no knowledge of a project or a stack.

### 10.23 The coder also sees the files that declare the classes an error names (PR 44.29)

Finding of RUN-0025 (SL-18, second round): a review blocker named `DepartmentOrmEntity`, but the file that declares it is not named by any path, so the coder guessed its fields with a double cast (SEC-06) in two attempts.

- `named_files` also lists the production files that declare a class, interface, type or enum whose CamelCase name appears in the feedback (`class Name`, `interface Name`, `type Name`, `enum Name`), after the files named by path and before their neighbours; at most `DECLARED = 6` files.
- General: it reads names and declarations only, so it needs no knowledge of a project or a stack.

### 10.24 Neighbours of a path-named file come first; a delete that leaves an importer is refused (PR 44.30)

Finding of RUN-0025 (SL-18, third round): the coverage gate named `role-based-claims-view-scope.ts` (0 %), and the coder deleted it but not `personnel.module.ts`, which imports it (TS2307), then re-created and deleted it four times. `personnel.module.ts` was never shown: the eight neighbour places went to files that import a class the feedback names (`EmployeeRepository`), listed before the importers of the file named by path.

- In `named_files` the order is: files named by path, files declaring a named class, the neighbours of the path-named files, then the neighbours of the declaring files; the cap `NEIGHBOURS` applies to the neighbours of the path-named files first and the rest share what is left (`NEIGHBOURS` in total).
- A coder answer that deletes a production file that another file still imports (after the answer's own writes and deletes) is refused before the sandbox runs, naming the files that import it. This is a code gate on the answer, with no knowledge of a project or a stack.

### 10.25 A test fix is judged against every test file, and the test writer sees the files it is asked about (PR 44.31)

Finding of RUN-0025 (SL-12): the coder asked, rightly, for a stale test to follow DR-0130; the test writer agreed twice, and the harness refused both answers with "TC-UT-0055 would have no test" for 12 ids, although every one of them had a test in another file. The check looked at the slice's own test files of this run only. The test writer also did not see the old file, so it rewrote it from memory.

- The "would have no test" check of a test writer's answer counts every test file in the workspace after the change (the answer's own files replace the old ones), not only the files this run of the slice wrote.
- The brief of the test writer for a coder question includes the test files that name the asked test ids and the files the question names by path, first among the shown files.

### 10.26 The system step keeps the code compilable and in scope (PR 44.32)

Finding of RUN-0025 (IT/ST fix rounds): the coder's fixes of the system step rewrote files outside the failure (`jwt-auth.guard.ts` lost an export that two files need, `client.ts` went from about 530 to 128 lines and a role comparison broke the menu), the run ended on code that did not compile, and the coder of that step never saw the review rules (SEC-06, SEC-07) that the slice coder sees.

- The coder of the system step gets the same review rules as the slice coder (`review_rules`).
- A coder answer (slice or system step) that rewrites an existing production file of 80 lines or more to less than 40 % of its length is refused before the sandbox runs, naming the file and the two sizes; the coder changes what the failure needs and keeps the rest.
- In the system step, a coder change that makes the type check fail is undone like one that breaks a unit test (10.12): the workspace is always compilable between attempts, because the system step starts from green slices and only a change that passes the type check is kept.
- The system step starts by running the type check once. If the code already does not compile (an earlier run ended that way), the errors go to the coder as the first feedback and no change is undone for a failing type check until the code has compiled once; a result that carries no verdict (a lost result file) counts as compiling.
- When IT and ST are green and the system step changed production files, a **reviewer pass** runs over the diff of the step against the start of the step, with the same checklists as the slices (including SEC-06 and SEC-07). Blockers go back to the coder, which runs the same fix attempt with the blockers as feedback; IT and ST run again after it. The pass stops on the rules of 4.5 (same blockers twice, no decrease in three reviews, `MAX_REVIEW_ROUNDS`) and then escalates like a slice.

### 10.27 The system step shows the files an error names, and starts with the build (PR 44.33)

Finding of RUN-0025 (first round with 10.26): four coder requests of the system step left out the four files the compile errors named, so the coder rewrote `jwt-auth.guard.ts` three times from guesses and `auth.controller.ts` called a method that does not exist. The brief of the system step chose files by the slices that own the failing cases and never used the feedback.

- `system_brief` lists the files the feedback names (`named_files`, 10.21 to 10.24) first, before the production code of the owning slices.
- While the code is known not to compile (10.26), the coder gets a **compile brief** instead: the compile errors, the named files and their neighbours, the conventions and nothing about failing cases; the e2e writer is not asked.
- While the code does not compile, the coder gets `COMPILE_EXTRA = 2` attempts beyond the limit, because each attempt can only remove errors (RUN-0025: 2, 2, 2, 1 errors, out of attempts at the last one).
- The list of cases not passing groups failed cases apart from cases that did not run; when at least half did not run, the text says that the system probably did not start and the build error comes first.

### 10.28 The coder sees what earlier attempts of the system step changed (PR 44.34)

Finding of RUN-0025 (second round with 10.27): the coder spent all four attempts on `auth.controller.ts`; each attempt saw the file only as it stood, so attempt 3 undid the `headers` that attempt 1 had added and attempt 4 added them again.

- From the second attempt of the system step on, both briefs (the system brief and the compile brief) carry a block **"What this step has changed so far"**: the unified diff of the production files against the start of the step (the same `before` snapshot the reviewer of 10.26 uses), cut to `HISTORY_CHARS = 4000` characters, test files left out.
- The block comes with one sentence: do not undo these changes unless they are the cause of the failure.
- With no change so far the block is left out.

### 10.29 Errors are remembered across undone attempts, and a fix may not break a passing IT or ST case (PR 44.35)

Finding of RUN-0025 (third round, `LOOP_STALL`): the undo of 10.26 works, but the feedback of the next attempt held only the newest error. The coder fixed A, broke B, was undone, fixed B and forgot A: a rewrite of `auth.controller.ts` dropped `@HttpCode(200)` and the 401 mapping that an earlier attempt had kept, so TC-IT-0023 went from passing to failing. Four IT cases failed because the test itself builds a token without the employee number that the design requires (DR-0130); the coder may not edit IT tests and never asked.

- **Memory of the step.** Whenever an attempt is undone (it broke the unit tests or the build), the next feedback carries the diff of the undone change (`UNDONE_CHARS = 2500`) and, from then on, the distinct errors met earlier in the step (the last `EARLIER_ERRORS = 4`, each cut to 600 characters) under the heading "Earlier in this step". The named-files rule (10.21) reads them too, so the files they name stay in front of the coder.
- **No regression of IT or ST.** A fix after which an IT or ST case that passed before the attempt does not pass is undone, like a broken unit test (10.12); the feedback names the cases and holds the undone diff. The results of the step are reset to those before the attempt.
- **Tests that contradict the design.** The brief of the system step tells the coder that when a failing case's test itself breaks the design or an access rule (for example a token without a claim the design requires), it asks the test writer through a question that names the test id, and does not loosen the production code.

Not part of this PR: the sweep of finished slices for access rules (SEC-07), and richer ST timeout feedback.

### 10.30 A failing ST case shows the screen code and the API it calls together (PR 44.35)

Finding of RUN-0025 (third round): eleven ST cases failed for one reason, a role name that the login API returns in lower case and `client.ts` compares in upper case. In the four coder requests of the round the client file and the login controller never appeared together, so nobody saw the mismatch.

- When a failing case is an ST case, `system_brief` puts after the files the feedback names (10.21) the **API counterparts** of the frontend: the backend interface files that hold, as quoted strings, the first and the last segment of a request path found in a frontend file whose path says api, client, auth or login (or that the feedback names). At most `API_COUNTERPARTS = 6` files, the same for every stack.
- Frontend files that make the requests stay in the brief as before.

### 10.31 A sweep of the access code before the system step is done (PR 44.36)

Finding of RUN-0025 (third round): IT and ST reached 30/30 and 45/49 but `HrAdminGuard` still admits `HR_STAFF` and `POST /access-control/users` still creates `SYSTEM_ADMIN`. The slices that wrote them were closed before SEC-07 existed, and the reviewer of the system step (10.26) only reads what the step changed, so the hole never reaches a reviewer.

- When the review of the system step is clean, one more review, the **access sweep**, reads the whole current access code: the production files of the interface layer plus the production files whose path says auth, guard, role, permission or access, as a diff against nothing, cut to `MAX_DIFF_CHARS`.
- The sweep keeps only issues of the security checks (`SEC-*`); other findings are logged and dropped, because the code was reviewed when its slice closed.
- Blockers go to the coder like the blockers of 10.26 and IT and ST run again; the sweep has its own rounds and stops on the same rules (4.5).

### 10.32 A finished run can reopen its system step (PR 44.37)

Finding of RUN-0025 (after 10.31): the run had ended `done`, so the access sweep could not run on its code; `masterba run impl --resume` accepts only stopped runs. A rule added to the system step (new review rules, a new gate) therefore never reached code that was finished before the rule existed.

- `masterba run impl --resume RUN-#### --reopen-system` accepts a run that ended `done`. The slices stay done (nothing is planned or re-run); the system step starts again with IT and ST, the reviewer of the step and the access sweep (10.31), and the run ends `done` again with a new report.
- The inputs check of a resume (same document versions) and the workspace restore still apply. A run that is not `done` refuses the flag (use plain `--resume`). The flag changes nothing else about a resume.
- The token budget and the tokens already used continue to count for the run.

### 10.33 A fix of the system step is proven by IT and ST before the step is done (PR 44.38)

Finding of RUN-0025 (reopened with 10.32): the access sweep found four real blockers and the coder fixed them, but IT and ST never ran again on the fixed code and the run ended `done`; measured afterwards, IT passed 46 of 97 tests and no ST case ran (the app no longer created its tables, and the initial admin lost every right). Causes: (a) a fix for a review blocker that ended early (code gates failed, the build broke, a unit test broke) returned with no failing case, so the loop went on to the next review instead of asking the coder again, and nothing re-ran IT or ST; (b) a review fix that turned `synchronize` off made the throw-away test database empty; (c) the role gate (45.3) took the error codes `FORBIDDEN` and `USER_ROLE_GRANT_FORBIDDEN` for roles; (d) the sweep dropped a DDD-01 blocker whose consequence was security (the grant rule lived in the controller); (e) no IT case covered what the fix changed.

- **A fix is owed until it is proven.** `_fix` marks its attempt complete only after the last step, the run of IT and ST. When a fix for review blockers ends early, the step asks the coder again with the early feedback (it counts as an attempt, with the same limit as any other) and does not go back to the reviewer. The step cannot end while the last attempt is not complete.
- **The throw-away test database may create its tables.** The environment of IT and ST gets `DB_SYNC=true` (the database is created empty for the step and dropped after it); the app keeps `synchronize` off by default (SEC-01).
- **The role gate ignores error codes.** A quoted code that ends in `_FORBIDDEN`, `_DENIED`, `_DENY`, `_UNAUTHORIZED`, `_INVALID`, `_REQUIRED`, `_EXPIRED`, `_NOT_FOUND`, `_ERROR`, `_FAILED` or `_CONFLICT`, or is `FORBIDDEN`, `UNAUTHORIZED`, `CONFLICT` or `ERROR`, is not a role code.
- **The sweep keeps what is a security matter.** Besides `SEC-*`, it keeps a blocker whose message or action names a right, role, permission, access, guard or authorisation (English or Japanese words), whatever its checklist.
- **A security fix asks for a test.** The feedback of the sweep and of review blockers about access tells the coder to ask the test writer, with a coder question, for an IT case that shows the fixed behaviour (the forbidden role gets 403).
- A fix that leaves no role able to do what the design gives to the first user (the initial admin locked out) is found by ST and IT now that they run; the stop reason and the decision agent of spec 45 take it from there.

### 10.34 A step that cannot run is a failure, and a stop leaves compiling code (PR 44.39)

Finding of RUN-0025 (reopened with 10.33): the access holes were closed and the initial admin could act again, but the run stopped with "still fail after 4 attempts" and an empty list of cases; the workspace did not compile (two unit test files still used the old signature of a service), an IT suite failed to run ("Test suite failed to run", 16 tests lost) and the results file still said IT 30/30. A resume then refused, because the test specs had new versions that the finished runs themselves had rendered.

- **A step that did not pass without naming a failing case still fails.** When the IT or ST step does not pass and every wanted case is accounted for (the cases that did not run were not listed, for example a whole suite that failed to load), the step names itself in the list of failing cases (`IT step`, `ST step`) and its output goes to the coder; the system step cannot end green on it. Cases of a suite that did not run count as "did not run".
- **A stop does not leave broken code.** The system step keeps a copy of the workspace (production and test files) taken whenever IT, ST and the unit tests were green. When the step stops and the type check of the workspace fails, the copy is put back, so the checkpoint and the next resume start from code that compiles. The stop reason says so.
- **The test specs a run renders are not inputs.** The check of a resume ignores the versions of `DOC-TEST_*` documents, whatever the flags: a finished or stopped run writes new versions itself (results, 10.32). A change of the design documents still refuses the resume.
- The initial admin that carries two role codes (a coder's own decision) is not recorded as a DR by this PR; the decision agent of spec 45 settles design gaps a run stopped on, and a change of seed roles that the design does not name stays visible in the diff and the report.

### 10.35 The system step survives unit tests that are red with IT and ST green (PR 44.40)

Finding of RUN-0025 (after 10.34): the system step ended with an `IndexError`. After a coder fix, IT and ST had no failing case but the unit tests were still red, so the list of cases still failing was not empty while the list of texts for the coder was. The crash left the coder's unfinished change in the working tree, and `--reopen-system` refused the run because it had ended `escalated`, not `done`.

- The failing unit cases come with their output: when IT and ST give no text, the output of the unit step is the text the coder gets, and the message of the mailbox says so. Nothing indexes an empty list.
- **An unexpected error does not leave a half change.** If the system step ends with an error that is not a stop (a bug of MasterBA), the workspace goes back to what it was when the step began (the checkpoint) before the error goes up.
- `--reopen-system` also accepts a run that ended `escalated` or waiting for input (not only `done`): the system step starts again from the checkpoint with IT, ST, the reviewer and the access sweep. A plain `--resume` of a `done` run is still refused.

### 10.36 A fix of an access blocker comes with an IT test (PR 44.41)

Decision of the owner (2026-12-21): the test writer must add IT cases whenever the review or the access sweep makes the coder fix who may do what. In RUN-0025 the sweep closed two holes, yet no IT case said "HR_STAFF cannot create an account" or "the roles `admin` and `hr_admin` do not pass `HrAdminGuard`", so the next change could open them again.

- When blockers about rights (the words of 10.33: role, permission, access, guard, authorisation, 権限, ロール and the like) were fixed by the coder and IT and ST are green again, the system step asks the **test writer** for tests of the fixed behaviour before it goes on. The question goes through the same path as a coder question (10.8): it names one IT case, the one whose text speaks most of rights (else the first IT case that has a test file), and says: extend the IT tests of that case with tests, named after it, that show each fixed behaviour with a real request (the forbidden role gets 403, the allowed role succeeds, a role the design does not name gets 403), without changing what the case already checks.
- IT then runs again. A new test that fails goes to the coder like any failing case, so a test that finds a hole that is still open makes the coder close it; the step cannot end before IT is green.
- The question is asked once for each round of blockers and does not count in the quota of the coder's questions.

### 10.37 Why 47 of 50 ST cases failed, and what the team could not see (PR 44.42)

Finding of RUN-0025 on a copy (2026-12-22), after UT and IT were nearly green: ST stayed at 3 of 50 for six rounds. The causes were five, four of them in the harness and not in the code:

1. **The e2e writer saw four errors out of 47.** It was asked about a failing group with the last 1500 characters of the runner output; the coder's memory of earlier rounds kept the last 600 characters of each output. Both are the tail, so the cases that failed first were never shown.
2. **The tests were written without a rule for the runner**: `getByLabel('氏名')` matches `氏名カナ` too (strict mode violation), and a CSV was given to `setInputFiles` as a `Uint8Array`, which that call reads as base64.
3. **The tests read accounts that do not exist.** Only the administrator is seeded; the cases that need an employee or a department head read `EMPLOYEE_LOGIN_ID`, an environment variable no file defines.
4. **IT did not meet the real guard.** The test writer replaced the application guard with a fake that attached a user, so the controllers read `request.user.userId` while the token carries `sub`, `loginId` and `roles`: seventeen ST cases got 401 although every IT case passed.

Rules:

- **Digest of failures.** The step keeps, for every case that failed in its last run, one entry: the case id and the head of the runner's message for that case (JUnit, at most `CASE_DIGEST_CHARS = 700` characters). `system_brief` lists the entries of the cases of the group it shows, and the question to the e2e writer carries the entries of its cases (at most five) instead of the tail of the output. A case with no message says so.
- **Rules for the e2e writer** (`agents/impl-e2e-writer.md`): `getByLabel`, `getByText` and `getByRole` with a name always take `exact: true`; a file is given to `setInputFiles` as `{ name, mimeType, buffer: Buffer.from(text, 'utf8') }`; only the administrator exists at the start, so a case that needs another user creates it through the administrator's API in a helper and signs in with it; a test reads only the environment variables the stack names.
- **Gate on environment variables.** A change of the e2e writer is refused when a file reads `process.env.<NAME>` and the name is not in `WorkspaceRules.e2e_env` (default `APP_URL`, `VITE_API_URL`, `ADMIN_LOGIN_ID`, `ADMIN_PASSWORD`), with the list in the message.
- **IT meets the real guard.** A change of the test writer is refused when a file under an IT folder replaces a guard (`overrideGuard(`, `overrideProvider(APP_GUARD`) or builds a request user by hand; the message says to sign in through the real login and send the token. The conventions say the same.
- **Auth contract gate** (TypeScript stacks): a touched file of the interface layer outside `identity` that declares its own shape for `request.user` (`user?: {` or `user: {`) is a problem: use `AuthenticatedRequest` and `TokenClaims` of `identity`, so a controller cannot read a claim the token does not carry.

Tests: the digest holds the head of each message and no more than the limit; the e2e question carries it; a file that reads an unknown variable, an IT file that overrides the guard and a controller with its own `user` type are refused, and the scaffold passes every gate.

### 10.38 The e2e writer's diagnosis reaches the coder; the contract gate reads every file (PR 44.43)

Finding of RUN-0025 on a copy (2026-12-22), the first run with 10.37: ST stayed at 3 of 50, and the two largest groups (15 cases with 401, 9 with a base64 error in the CSV upload) did not move. The transcript shows why:

1. **The diagnosis was thrown away.** The e2e writer named the cause exactly (the controllers read `request.user.userId`, the token carries `sub`), but it was asked inside `_review_e2e`, which dropped the answer; the coder's brief never contained it, and the coder never opened the controllers.
2. **The contract gate looked at touched files only.** The three controllers with their own `user` shape were written before the gate existed and the coder had no reason to touch them.
3. **A writer that keeps the file keeps the bug.** The CSV helper used `new TextEncoder().encode(...)` as the upload buffer; the rule was in the brief three times and the writer answered KEEP each time.
4. **The group digest was missing in two of five briefs** of the fix attempts.

Rules:

- **The answer reaches the coder.** `_review_e2e` returns the writer's answer (its note, at most 1,200 characters, and the note of a refused change). `_fix` puts it at the top of the feedback of that attempt, under the line "The e2e writer reports about the app:". An answer that only says the tests are kept still goes, so the coder sees the reason.
- **The contract gate is a sweep.** At the start of the system step and before it may finish, `check_auth_contract` runs over every file of the workspace, not only the touched ones. Its problems are blockers: the coder gets them as feedback and the step does not end while one is left.
- **Normalised in code.** A test file that gives `setInputFiles` a `buffer: new TextEncoder().encode(x)` is rewritten to `buffer: Buffer.from(x, 'utf8')` before the suite runs (like `use_base_test`, no model call). A change of the e2e writer that still has a `TextEncoder` or `Uint8Array` buffer in `setInputFiles` is refused.
- **The digest is always in the brief.** The digest of the group is built from the failures of the last run for every case of the group; when none of them has an entry the brief says that the report holds no message for them.

Tests: the writer's note is in the coder's feedback of the next attempt; a controller with its own `user` type that nobody touched blocks the end of the step; the CSV buffer is rewritten; an e2e change with a `Uint8Array` buffer is refused; the digest heading is present when the group has no entry.

### 10.39 Test data satisfies the input rules of the design (PR 44.44)

Finding of RUN-0025 on a copy (2026-12-23), after 10.38: the 401 group was gone and 14 ST cases stopped at 「氏名は全角で入力してください」: the helper that creates an employee through the API built the name from an ASCII prefix, a timestamp and a random number, and the design (and so the app) demands full-width characters. The runner message reached the e2e writer, but its rules said nothing about generated data.

Rule: `agents/impl-e2e-writer.md` says that every value a test generates (names, codes, e-mail addresses, dates, amounts) satisfies the input rules of the design for its field: its character class, length and format. A suffix that keeps a value unique is made of characters the field allows (for a full-width name, full-width digits or kana), and a test that gets an input-rule message from the app changes its data, not the app.

Tests: the prompt carries the rule (a prompt-content test).

### 10.40 An IT case keeps its test in the IT folder (PR 44.44)

Finding of RUN-0025 on a copy (2026-12-23): to answer a question about two performance cases (TC-IT-0027 and 0028), the test writer deleted their IT file and wrote them again as an end-to-end test under `e2e/tests`, with environment variables nothing defines. IT then counted two cases fewer and ST gained two it could not pass: the cases were moved out of the step that owns them, not fixed.

Rule: `change_problems` refuses a change of the test writer that writes a file under `WorkspaceRules.e2e_root`; those files belong to the e2e writer, and its own gate on environment variables applies to them. A test writer that thinks a case cannot be an IT case says so in its answer, and the coder or the decision agent settles it.

Test: a test writer change with a file under the e2e folder is refused, the same change by the e2e writer is not.

### 10.41 A secret that is already in the file comes back when the file is written (PR 44.45)

Finding of RUN-0025 on a copy (2026-12-23): after 10.39 the e2e writer corrected `e2e/tests/support.ts` four times (the full-width name helper) and every time the change was refused. The file holds the passwords of the test accounts the writer creates through the administrator's API; the masker (spec 30) shows them to the model as `⟦SECRET-4⟧` and so on, the writer returns the whole file with the placeholders in it, and 10.14 refuses a file that holds one. The 10.14 rule was made for a placeholder that stands for a secret the writer never saw; here it stands for a literal that is already in the same file, and no change to that file could ever pass.

Rules:

- **Restore from the file itself.** When the answer of an agent that writes files comes back (`_call`), a `⟦SECRET-n⟧` token in a file's content is replaced by its original value if, and only if, that value occurs in the current content of the same path. The masker keeps the table of its own tokens; it gains `restore_secrets(text, source)` for this. A token whose value is not in that file, or a file that does not exist yet, keeps the token and 10.14 refuses it as before: a secret is never carried to another file.
- **Why it is safe.** The value is already on disk in that file and nothing new reaches the model: the model only saw the token.
- **The prompt.** The e2e writer prompt says that the password of a test account it creates is generated at run time (for example `crypto.randomUUID()`) or read from the administrator's variables, so that new literals do not appear.

Tests: a token whose value is in the same file is restored; the same token in another file, and in a new file, is not (and the change is then refused); the masker restores nothing for a value that is not in the source.

### 10.42 Shift left: an e2e test calls only routes the application has (PR 44.46)

Direction of the owner (2026-12-23): the faults of the system step are found late and cost many rounds of tokens; find them where they are written. In RUN-0025 eight ST cases failed with `Cannot POST /auth/users` for several rounds: the e2e writer had invented a route to create a user, and nothing compared its test with the controllers that were already in the workspace.

First rule of the shift (more follow, each in its own PR: a smoke ST per screen slice, one source of routes and input rules in every brief):

- **Route check at write time.** `impl/e2e_routes.py` reads the HTTP calls of an e2e file (`'POST', '/path'` and `.post('/path')` forms, a `${...}` segment is a parameter) and the routes of the application (`design_scope.code_routes` over the production files of the workspace). A change of the e2e writer is refused when a call has no route in the application that it matches (same method, path equal up to a global prefix such as `/api`). The message lists the routes of the application that share the first segment, or the first routes of the application when none does, and says that a missing function is asked from the coder, not invented in the test.
- **Not checked, so never wrong.** An application with no route in the workspace, a path that starts with a variable, and a call the reader cannot parse are not checked.
- **Existing files too.** The question to the e2e writer about a failing group (10.19) carries the same problems for the e2e files already in the workspace, so a call to a route that does not exist is named before the first sandbox run.

Tests: a call to a missing route is refused and names routes of the same first segment; a route with a prefix or a parameter matches; an application without routes is not checked; the question to the e2e writer carries the problems of the existing files.

### 10.43 The e2e writer is given the routes and roles of the application (PR 44.47)

Finding of RUN-0025 on a copy (2026-12-23), the second half of the shift left: the first brief of the e2e writer held the ST cases, the screens and the frontend, but no backend file, so it invented `POST /auth/users`, and it opened the department head's list as the administrator because nothing told it that `GET /manager/employees` needs `DEPARTMENT_MANAGER`. 10.42 refuses the invented route after the fact; this gives the writer the truth before it writes.

Rule: `e2e_brief` has a section "## Routes of the application" with one line per route of the production code: `METHOD /path (roles: A, B)`. The roles are those of the role decorators (`@RequireRoles(...)`, `@Roles(...)`) on the route or its controller class; a route with none shows `(no role named)`. The section is built from the files, so it follows every change of the coder, and it is left out when the application declares no route. A short line in the prompt says that a test calls only these routes and signs in with an account that has a role the route names.

Tests: the table has the method, the full path and the roles of a route (decorator on the route, on the class, none); the brief of the e2e writer contains it.

### 10.44 Accounts of the roles for ST, and the whole e2e suite is checked (PR 44.48)

Findings of RUN-0025 on a copy (2026-12-23), after 10.42 and 10.43 worked: (a) the route check read only the files the e2e writer had just written, so `support.ts` kept calling `POST /auth/users` and 8 cases failed again; (b) the design never says how a sign-in account of a role other than the administrator comes to exist (no screen, no process, no seed; the table of accounts has no link to an employee), so about 14 ST cases that sign in as an employee or a department head cannot pass whatever the test says. (b) is a design gap, the kind spec 45 section 2 lets the team settle with a DR of its own.

Rules:

- **The whole suite is checked.** A suite already in the workspace is kept (10.13) only if none of its calls goes to a route the application lacks; otherwise the e2e writer is called with those problems as its first feedback and rewrites it.
- **Accounts of other roles come from the environment.** A key the application reads that ends in `_LOGIN_ID` or `_PASSWORD` (`impl/test_accounts.py`, read from the source and `.env.example` like the secret keys of 45 section 6) gets a generated value in the IT and ST steps, the same one for the application and for the tests; a login id is `u` plus random hex, a password (the administrator's too) 16 random characters that always hold an upper case letter, a lower case letter, a digit and a symbol: a seed that checks its password against the design's rule must not refuse it by chance (a plain random token has no symbol in almost half of the runs). The e2e writer may read such a key (the environment gate of 10.14 allows the names the application reads) and its brief says so. Nothing is written in the repository.
- **A missing provisioning is a design gap.** When the routes of the application name more than one role, no route creates an account (a POST under `users`, `accounts` or `credentials`) and the application reads no such key, the system step stops before it writes any test, with a reason that is not one of section 4 of spec 45, so the decision agent may settle it. The reason names the roles, says that the design does not define how an account of each role is created, and proposes the convention: the seed of the environment creates one account per role from `<ROLE>_LOGIN_ID` and `<ROLE>_PASSWORD`, linked to the employee the design names for that role when the design has such a link. The DR's items are the identity and account items, so only those slices re-run; once the application reads the keys the gap is closed and the step goes on.

Tests: a suite with a call to a missing route is rewritten (writer called, with the problem); a key of the application that ends in `_LOGIN_ID` is passed to the step with a value and the e2e gate accepts reading it; two roles with no way to create accounts stop the step with a settleable reason, and one role, or an account route, or a key, does not.

### 10.45 Error codes with a prefix are not roles (PR 44.49)

Finding of RUN-0025 on a copy (2026-12-23): slice SL-18 stopped in the scope gate (spec 45 section 5, 10.33) because constants such as `INVALID_PROVISIONING_ROLES`, `INVALID_STORED_USER_ROLE` and `INVALID_ACCOUNT_ASSIGNMENT`, quoted on lines that talk about roles, were read as role codes the design does not name. The gate already skipped codes that end in `_INVALID`, `_FORBIDDEN` and the like; the same error words as a **prefix** (`INVALID_`, `UNKNOWN_`, `MISSING_`) are skipped too. A role code a decision in force names stays accepted as before.

Tests: `INVALID_STORED_USER_ROLE`, `UNKNOWN_ROLE` and `MISSING_ROLE_ASSIGNMENT` raise no role problem; `SYSTEM_ADMIN` still does when no document or decision names it.

### 10.46 The same failure twice is put to the test writer (PR 44.50)

Finding of RUN-0025 on a copy (2026-12-23): slice SL-18 stayed red for four attempts of the coder on one case (TC-UT-0105): the test checked an internal field of the ORM's metadata (`mode: "primary"`) that the ORM never sets, so no code could turn it green; the coder tried four times and the slice stopped. The same test writer had earlier used a property that does not exist. Spec 44 10.4 sends a failure to the test writer only when the errors are in the test files (compile or lint), not when a test compiles and asserts a thing that cannot be true.

Rule: when the green run of a slice fails the **same case with the same message head** twice in a row, the test writer is asked once for that case (not counted in the questions of the coder): "this test fails twice with the same message while the code was changed in between; decide whether the test asserts something the code or the framework cannot give (an internal field of a library, a value the library never sets, a timing); if so correct the test to check the behaviour the case describes (for a schema, by a query or a round trip, not by metadata of the ORM), and keep what the case checks; if the test is right, answer what the code must do". The answer goes to the coder like any answer of the test writer. It is asked once per case and slice. The prompt of the test writer gets the same advice for the first writing: check behaviour, not the internals of a library.

Tests: two equal failures of one case in a row ask the test writer once; a different message, or a first failure, does not; the third equal failure does not ask again.

### 10.47 A red run reads plain text and accepts a behaviour that is already built (PR 44.51)

Finding of RUN-0025 on a copy (2026-12-23): slice SL-19 stopped in four attempts of the test writer. The writer's new test file did not compile (`error TS2554: Expected 1 arguments, but got 2`), but the runner prints its errors with ANSI colour codes (`ESC[91merror ESC[0m ESC[90mTS2554`), so the patterns of the red check (`error TS\d+`, section 10.22) matched nothing. The broken file was not seen as one that failed to load; the cases of the slice still passed in an older file, and the writer was told only "already passes" four times. The behaviour of SL-19 had also been built by an earlier slice, so a test that compiles would pass at once and no red is possible.

Rules:

- **Plain text.** The output of every sandbox step is cleaned of ANSI escape sequences before the red check reads it and before `failure_text` hands it to the coder or the writer.
- **A file that does not load stays a valid red.** A missing module or method of the production code is the red the writer wants, so a load failure is not turned into a problem of the writer; with the colour codes gone it is recognised, the cases of that file are no longer counted as passed by an older file, and its error lines reach the coder as plain text, who takes a fault of the test file itself to the writer through the questions of section 10.4.
- **A behaviour that is already built is confirmed, not forced red.** When the files of the writer load and the only problem of two attempts in a row is that the same cases already pass, the red step ends: the cases are confirmed green by tests that carry their ids, the transcript says so ("already built, confirmed green"), and the slice goes on to the gates and the review like any other. A case that fails for another reason, or a file that does not load, never takes this path.

Tests: a compile error printed with colour codes is read as a load failure (no "already passes" for its cases) and `failure_text` shows it without codes; the first "already passes" asks the writer again, the second equal one ends the red step; a case that fails, or a file that does not load, never takes the confirmed path.

### 10.48 One refusal behind most ST failures is a design gap (PR 44.52)

Finding of RUN-0025 on a copy (2026-12-23): after the account change of 10.44 the seed account held only the system administrator role, and the design lets that role call nothing but the account route. The e2e setup logs in as that account to create departments, positions and employees, so 47 of 50 failing ST cases carried the same refusal ("この操作を行う権限がありません") from the setup. The coder cannot fix it without loosening an access rule, the design does not say which account may prepare the master data, and the ST count fell from 10 to 2. The coder fix loop spent its rounds on it and the run reached no stop that the decision agent could settle.

Rule: after IT and ST ran, when at least 10 ST cases ran, at least half of them fail, and **70 % or more of the failing ST cases** carry the same permission refusal (the same message head with a refusal word: 403, forbidden, permission, 権限, 認可), the system step stops before the coder is asked to fix anything, with a reason that is not one of section 4 of spec 45: `system: design gap: N of M ST cases are refused with "<message>" in the same call; the design does not say which account may do it`. The text adds the question to settle: which role or seed account may perform the setup the tests need (for example the first account of the role that owns that data), without loosening an access rule of a requirement. The decision agent may settle it with a DR like any design gap; the DR re-runs only the affected slices (10.3).

Tests: 12 failing ST cases of 14 with one 403 message stop with a settleable reason; the same count with different messages, fewer than 10 ST cases, or a message without a refusal word do not.

### 10.49 A model call has a total deadline (PR 44.53)

Finding of RUN-0025 on a copy (2026-12-23): a coder call to the gateway never returned; the run sat for 85 minutes with no output and the container went unhealthy. The client timeout (spec 33 section 7, 600 s) is a timeout for each read, so a gateway that keeps the connection alive without sending the answer is never cut.

Rule: `AnthropicLLM` gives each request a **total deadline** of 900 seconds (`MASTERBA_REQUEST_DEADLINE`, a positive number of seconds). When the deadline passes, the call is abandoned and sent once more; a second deadline raises `LLMError("model request failed: no answer within N seconds (2 tries)")`, which stops the run like any model failure and keeps its checkpoint, so `--resume` continues. The deadline does not apply to the wait of a rate limit retry (spec 40).

Tests: a call that never returns is retried once and then raises; a call that returns after one hang succeeds; a normal call is unchanged.

## 11. Delivery plan (phased PRs)

Each PR keeps `pytest`, `ruff`, `mypy` and the frontend tests green, and updates `docs/architecture/` and `11-code-map.md`.

| PR | Content | Done when |
|---|---|---|
| 44.0 | This spec; constitution amendments (folder, ids, commit scope) | Owner approves (done 2026-12-12) |
| 44.1 | Data contracts: `CODE-`/`BC-`/`SL-` ids, `code/index.json`, `DomainModel`, `SlicePlan`, stack profile loader, `last_result` on test cases, `result_only` diff, `Sandbox` protocol with `FakeSandbox` | Existing tests pass unchanged; new model tests |
| 44.2 | `DockerSandbox`, two stack profiles with scaffold (including the `identity` context of section 14.1) and images, compose `sandbox` profile, `doctor` check, `sandbox build` | Each scaffold is green in the real sandbox; network and host-path refusal tests pass |
| 44.3 | Architect + gate, scaffold filling, TDD slice loop (test writer, coder), checkpoints, model tiers and upgrade; backend only, fake model end to end | A fake-model run on the demo chain goes red → green per slice and commits |
| 44.4 | Code gates, reviewer and checklists, refactor loop, early stops | Gate and review loops tested with fakes |
| 44.5a | Frontend slices (React), IT with PostgreSQL, ST with Playwright, the end-to-end writer and the system step | IT and ST of both scaffolds pass in the real sandbox; a fake run fixes a failing IT case |
| 44.5b | Reports, RTM columns, Excel report | Full fake run produces all reports |
| 44.6 | Dashboard tab, API routes, zip download | API and UI tests pass; the tab renders in Japanese |
| 44.7 | Change management (impact to code, re-run from a DR); live run of `timesheet_ja.md` on one stack, measured as spec 38 section 6 | A DR re-runs only the affected slices (fake-model test); live run reaches `done` or the reasons are recorded |

## 12. Acceptance criteria

1. `run impl` refuses to start before the `detail` review is approved, and without a working sandbox, with a clear message in each case.
2. A fake-model run on the demo chain produces a domain model, a slice plan, a workspace that builds, tests for every UT and IT case in the plan, and a report where every test result comes from JUnit XML.
3. For every slice the transcript shows a red run before the first green run.
4. The layer gate rejects a domain file that imports the ORM; the dependency gate rejects an import outside the allow-list; the coder cannot change a test.
5. Inside the sandbox, a test that opens a network connection, reads `/work` or reads an environment variable of MasterBA fails; a test that runs longer than the limit is `error`.
6. Trace: every production file maps to at least one design item, every test to a test case, and the RTM shows requirement → design → code → test → result.
7. The model tier of each call follows section 5, and a twice-failing slice is retried with the strong tier.
8. An escalated run keeps its green slices; `--resume` continues from the next slice.
9. A DR on a detail-design item lists the affected code units and re-runs only their slices.
10. `uv run pytest`, `ruff`, `mypy` and `node --test` in `frontend/` pass.

## 13. Risks

- **Socket access is host access.** Anyone who controls the Docker API controls the host. The proxy limits the calls, the profile is opt-in, and the doctor check says so. A later option is a separate runner host.
- **Cost.** A system of 10 to 20 slices is many model calls. Slices keep each call small, patches keep outputs small (spec 38), light models do routine work, and the run budget and early stops (spec 37) bound the spend.
- **Model reliability on free gateway models.** The Phase 5 live run never reached `done` on those models. The first live run (PR 44.7) uses the strongest available model for the strong tier and records the results before any claim of quality.
- **Allow-list too narrow.** An agent that needs a package outside the list fails the dependency gate. The fix is a reviewed change to `profile.toml` and the image, not network access in the sandbox.

## 14. Decisions of the owner (2026-12-12)

1. **ORM**: TypeORM for NestJS, SQLAlchemy 2 for FastAPI.
2. **Auth**: every generated system includes a local JWT login. The scaffold provides it (section 14.1), so the agents do not write it from scratch.
3. **Coverage**: line coverage of at least 80 % on the `domain` and `application` layers (section 7), not the whole backend.

### 14.1 Auth in the scaffold

Each stack's scaffold contains an `identity` bounded context, already green: a `User` aggregate (id, login id, password hash, roles), a repository, `POST /auth/login` returning a signed JWT (HS256, 1 hour, secret read from the environment at start, a random value generated in the sandbox), a guard or dependency that checks the token on every route except login and health, and a React login screen that stores the token in memory and sends it as a bearer header. Passwords are hashed with `bcryptjs` (NestJS, pure JavaScript, so the image needs no compiler) or `bcrypt` (FastAPI); JWTs are signed with `@nestjs/jwt` or `PyJWT`. All are in `allowed_dependencies`.

- The architect treats `identity` as an existing context: it maps login and role items of the design to it, and adds roles or permissions from the design as data (role names on routes), not as new auth code.
- Every API route generated by the coder is protected by default; a route the design marks as public must say so in its `@trace` header, and the security checklist flags any other unprotected route.
- IT tests log in through `POST /auth/login` with a seeded test user; ST tests use the login screen.
- The JWT secret is never committed: `workspace/.env.example` names it, the compose file reads it from `.env`.
