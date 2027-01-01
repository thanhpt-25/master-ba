# MasterBA

MasterBA is a multi-agent system that generates and maintains Japanese SIer V-Waterfall (IPA model) deliverables: BRD, SRS, basic design, detail design and their test specifications, as Excel in a company's own layout (and as Markdown). From the approved design it can also build the system itself, frontend and backend, and run the unit, integration and system tests in a Docker sandbox. Every document is versioned, every item traces to the requirement it came from, and a requirement change can be pushed through its dependent documents and into the code.

![Project overview: the next step, the V-model and its phases](docs/images/overview.png)

**Contents:** [Concept](#concept) · [Architecture](#architecture) · [Status](#status) · [Getting started](#getting-started) · [Development](#development). To try it with a team, read the [pilot guide](docs/pilot/pilot-guide.md) ([日本語](docs/pilot/pilot-guide.ja.md)) and the [deployment runbook](docs/pilot/deployment-runbook.md).

```
Customer requirements
        │
        ▼
BRD (業務要件定義書) ──────────────────────────── UAT (not generated yet)
        │
        ▼
SRS (システム要件定義書) ───────────────────────── ST specification
        │
        ▼
Basic design (基本設計書) ──────────────────────── IT specification (結合テスト)
        │
        ▼
Detail design (詳細設計書) ─────────────────────── UT specification (単体テスト)
        │                                                 │
        └──────────────▶ Implementation (製造) ◀──────────┘
                 code + UT, IT and ST results
```

A person reviews each phase before the next one starts: the stages do not run end to end on their own.

```
intake ─▶ BRD ─▶ [review] ─▶ SRS ─▶ [review] ─▶ Basic design + IT/ST ─▶ [review] ─▶ Detail design + UT ─▶ [review] ─▶ code (optional)
              ▲                  ▲
              │ reject with comments: a writer and QA team writes the next version
              │
   side loops: customer questions · Decision Records · knowledge base
```

## Concept

### Why the work is split into content and layout

A language model drafts text well but reproduces a spreadsheet cell by cell poorly, so agents never touch Excel: they return structured JSON, a deterministic renderer fills the workbook, and the two layers share only a schema. Consequences:

- A company's template can change, or be replaced with one calibrated from its own sample, without regenerating any content.
- Rendering the same JSON twice gives byte-identical files, so a re-render of unchanged content is not a git change.
- What a model said and how it was laid out can be reviewed separately.

### Identifiers and stability

Models never invent identifiers; code assigns them once a stage passes its gates.

| Kind | Form | Example |
|---|---|---|
| Project | `PRJ-###` | `PRJ-001` |
| Requirement | `REQ-####` | `REQ-0002` |
| Document | `DOC-<TYPE>-####` | `DOC-BRD-0001` |
| Item inside a document | `<document>#item.<n>` | `DOC-SRS-0001#item.4` |
| Test case | `TC-<LEVEL>-####` | `TC-IT-0003` |
| Decision record | `DR-####` | `DR-0001` |
| Team run | `RUN-####` | `RUN-0007` |
| Customer question | `Q-####` | `Q-0004` |
| Knowledge source and chunk | `KB-####`, and `KB-####` + `#chunk.<n>` | `KB-0001#chunk.3` |
| Phase review | `REV-####` | `REV-0002` |
| Code unit, slice of an implementation run | `CODE-####`, `SL-##` | `CODE-0012`, `SL-03` |

Documents version with integers and a version is never overwritten. The ID stability rule: a new version may not drop an item id or bring a dropped one back. Impact analysis relies on it — a link from `REQ-0002` to `DOC-SRS-0001#item.4` must still mean the same thing after the fourth revision.

### Traceability

Trace links point upstream to downstream and carry a type: `realizes` (requirement to design item), `tests` (item to test case), and `derives_from`, `verifies` and `implements`. A change request is answered by walking these edges — listing the documents and items a requirement touches, or the requirements an item/test case verifies — without asking a model.

### Teams, gates and escalation

Each stage runs as a small team, not a single call, in the same shape every time:

1. The writer returns a draft through a forced tool call, so output is structured and schema-validated.
2. A deterministic gate checks what code can check — citations land in the intake text with the quote a substring of the cited lines, titles are unique, every upstream item is covered. Errors go straight back to the writer, no QA call spent.
3. A QA reviewer works from a checklist in `skills/qa-review/checklists/<stage>.toml`: the model only reports issues, code computes the verdict, and the checklist caps how severe an issue can be.
4. The loop repeats until the draft passes or a limit is reached (`team_max_rounds`, `team_token_budget` in the project config).

A project has a token budget per run (100,000 by default) and a round limit per stage (3 by default). Hitting a limit escalates the run: it exits with code 3 and nothing business-related is written. A failed model request (timeout, connection, gateway) escalates the same way so the run can be resumed. Design stages add a tester, who may question the designer through a mailbox (at most two exchanges per cycle); a question about an already-answered item is reported as an open question for the customer instead of blocking the loop.

### Review gates between phases

A finished stage stores its documents `in_review`; the next stage refuses to start until a person approves the phase. The reviewer approves (documents become `approved`, a review record `reviews/REV-####.json` is committed) or rejects with comments, which becomes a `review_feedback` Decision Record: the reviser writes version n+1 for another review and marks the rejected version `superseded`. Basic design is reviewed with its IT/ST specs, detail design with its UT spec. The gate is a project setting, on by default (`init-project --no-review-gates` turns it off for scripted runs).

### Customer questions

What only the customer can settle is never guessed. Writers, the tester and QA raise questions into a ledger (`questions/Q-####.json`). An answer becomes an approved clarification Decision Record; every later model call gets answered points as `<confirmed>` facts and unanswered ones as `<open_questions>`, and no stage may state an answer to an open question even if the intake or a knowledge passage contains one.

### Knowledge base

A project can hold reference files (glossaries, standards, earlier specs — `.md`, `.txt`, `.xlsx`, `.docx`, `.pdf`), split into chunks and indexed locally: always a keyword index, plus local-embedding vectors with the optional `rag` extra. Each writer gets matching passages in an escaped `<knowledge>` block, may cite them by chunk, and code checks every citation before QA sees the draft; QA gets the same block and may block a draft that contradicts it. Citations become trace links, so replacing or removing a cited source proposes a Decision Record.

### Change management

A decision record (DR) is how a change enters the system: proposed, approved, propagated, closed (a rejected record closes immediately). The default is a manual gate: nothing is revised until a person approves the record and starts the propagation. With `init-project --propagation-mode auto` (or the project setting) an approval or an answered question starts it at once.

On approval, the system computes impact from the trace graph and orders the affected documents along the V (BRD, SRS, basic design, IT, ST, detail design, UT), then runs one writer+QA team per document to propagate. The reviser agent never rewrites a document — it returns a patch of `update`/`add`/`remove` operations that a pure function applies, so items the patch doesn't mention stay byte-identical with stable ids. Before the first document, one model call looks for statements above the change that now contradict it, and those documents join the list. Each result lands as version n+1 with a before/after diff; a rerun resumes from documents not yet done. Records that touch the same document are propagated in the order of their ids.

The diff itself has two levels: a structural comparison by item id, and a reworded-vs-structural classification by text similarity (any numeric change always counts as structural).

### Implementation

After detail design is approved, `run impl` builds the system in the stack you pick: NestJS or FastAPI with React and PostgreSQL. The team works by DDD and TDD, without a person inside the run:

1. A design reader looks for gaps (who creates the first account, what an error returns) before any code is paid for.
2. The architect turns the design into a domain model and a plan of slices. Each slice goes red, green, code gates, review: the test writer writes tests from the UT and IT cases, the coder makes them pass, and code checks layers, dependencies, coverage and that nothing beyond the design was added.
3. IT runs against PostgreSQL and ST with Playwright, as soon as the slices a case needs are built and once more over the whole system.
4. When the design has a gap, a decision agent settles it with a Decision Record of its own and re-runs only the affected slices. It may never loosen access, money, personal data or working-hours rules, and it makes at most `autonomous_dr_limit` decisions per run (default 10). They are listed in the run report for you to review.

Generated code runs only in throw-away containers. The code, its report and one commit per step live in the project's git like the documents, and test results are written back into the test specifications. The generated repository starts with `docker compose up` and carries its database migrations.

### Sensitive data

Before a model call, secrets, personal data and the project's own list of terms are replaced by tokens, and restored in the answer (a secret never is). An intake, knowledge file or answer that holds a secret is refused. See [the guardrails](docs/architecture/10-sensitive-data-guardrails.md).

### Company templates

Defaults follow common SIer layouts in `templates/default/`; a company can override them. A template set can be private, shared with named users or public, and a project can switch sets without regenerating content. Given a sample workbook, calibration reads the sheets, finds the header row, matches column labels against Japanese/English synonyms, optionally asks a model to refine the mapping, and writes a draft template. A validation gate checks every sheet, cell and field; the renderer ignores the draft until the owner of the set or an administrator confirms it, and any later edit removes the confirmation.

## Architecture

```
                          ┌────────────────────────────┐
                          │ CLI (masterba)  Dashboard  │   cli.py, api/, frontend/
                          └─────────────┬──────────────┘
                                        │ same library calls, same git history
                          ┌─────────────▼──────────────┐
                          │ pipeline/   change/        │   stages, decision records
                          │ review/     questions/     │   phase gates, customer questions
                          │ knowledge/  impl/          │   retrieval; code gates and sandbox
                          └───────┬─────────────┬──────┘
                                  │             │
                  ┌───────────────▼───┐   ┌─────▼────────────────┐
                  │ team/  agents/    │   │ rendering/           │
                  │ gates, QA, loops  │   │ JSON → xlsx, md      │
                  └───────┬───────────┘   └─────┬────────────────┘
                          │                     │
                  ┌───────▼───────┐             │
                  │ llm/          │             │
                  │ LLM protocol  │             │
                  └───────────────┘             │
                          ┌─────────────────────▼────────────────┐
                          │ trace_store/   models/   diff/       │
                          │ files in a git work tree, one commit │
                          │ per business action                  │
                          └──────────────────────────────────────┘
```

### Packages

| Package | Role |
|---|---|
| `models/` | Frozen Pydantic v2 models. They are the single source of truth; `schemas/*.schema.json` is generated from them and a test fails if the two drift. |
| `trace_store/` | A file-based project store under `projects/<project_id>/`. Each business action is one git commit, and `commit_paths` commits only the files it wrote. `graph.py` answers impact and requirements-traceability-matrix queries by walking trace edges only. |
| `rendering/` | The renderer. A `TemplateDefinition` holds a sheet map, typed cell bindings (tables, header cells, numbering) and validation rules. Strings are always written as text, never as formulas. |
| `llm/` | The `LLM` protocol (`generate(system, user, output, tool_name)`), an Anthropic implementation that forces a tool call, one that runs the signed-in Claude Code, a meter for the per-user limits, and a `FakeLLM` that every automated test uses. |
| `agents/` | One module per agent, with its prompt in `agents/*.md` at the repository root. The requirements analyst, SRS writer, design and test writers, detail and unit-test writers, and the stage-neutral QA reviewer. |
| `team/` | The Phase Team runtime: a run workspace with tasks, a mailbox, a token budget, escalations and a single-writer check; the loops of the document stages and of the implementation. |
| `pipeline/` | `run_brd`, `run_srs`, `run_basic_design` and `run_detail_design`. Each runs its team and, only if the team is done, assigns ids, writes the document, links it and renders it. `run_impl` builds the code. |
| `impl/`, `stacks/` | The Implementation phase: stack profiles with their scaffold and conventions, the Docker sandbox, code gates, the decision agent and the run report. |
| `change/` | Decision record lifecycle, impact analysis, patches, the reviser and propagation. |
| `review/` | Phase review gates: the gate the pipelines check before a stage starts (`gates.py`), and approve and reject (`actions.py`). |
| `questions/` | The ledger of customer questions, answers as clarification DRs, and the `<confirmed>` and `<open_questions>` blocks. |
| `knowledge/` | The project knowledge base: upload checks, extraction, keyword and optional vector indexes, the hybrid retriever, the `<knowledge>` block and the citation gate. |
| `calibration/`, `library/` | Profile, heuristic mapper, optional model refinement, validation gate, build and confirmation of company templates; and the template library: who may use a set, what it covers, switching and cloning. |
| `guard/` | Detection and masking of secrets and personal data. |
| `quality/` | Style checks and the quality report of a project, without a model. |
| `accounts/` | Project access, usage ledger and limits, audit log and model prices. |
| `api/`, `frontend/` | The dashboard. FastAPI on the server; plain ES modules in the browser with no build step. The project overview opens with a workflow strip: phases in order, the review gate between them, the next action. |
| `diff/` | Structural diff by item id and the reworded or structural classifier. |

### What happens when a stage runs

Taking `masterba run srs` as the example:

1. The CLI opens the project and loads the latest BRD; with review gates on, it refuses to start while the BRD phase is still in review.
2. The SRS writer drafts from the BRD, confirmed facts, open questions and matching knowledge passages; the coverage gate checks every BRD requirement is addressed, the citation gate checks every knowledge citation.
3. QA checks the draft against `srs.toml`; the loop repeats within its limits.
4. On success the pipeline assigns ids, writes `json/srs/DOC-SRS-0001.v1.json` (`in_review` with gates on), writes trace links, renders `xlsx/srs/DOC-SRS-0001.v1.xlsx` with the company template and `md/srs/DOC-SRS-0001.v1.md`, and commits. New customer questions go into the ledger.
5. The run record (summary, tasks, mailbox) is committed once at the end; raw transcripts stay local and git-ignored.

### Project layout on disk

```
projects/PRJ-001/
  project.json                 language, company id, team limits, review_gates
  intake/                      customer text as supplied
  requirements/REQ-0001.json
  json/<type>/DOC-<TYPE>-0001.v1.json
  xlsx/<type>/DOC-<TYPE>-0001.v1.xlsx
  md/<type>/DOC-<TYPE>-0001.v1.md
  traceability/links.json
  decision-records/DR-0001.json  (+ .impact.json, .propagation.json)
  questions/Q-0001.json        the customer questions ledger
  reviews/REV-0001.json        phase approvals and rejections
  knowledge/manifest.json      knowledge sources (sources/ and index/ are gitignored)
  runs/RUN-0001/               team-summary.json, team-tasks.json, mailbox.json
  code/                        the implementation: stack.json, domain-model.json, index.json,
                               reports/RUN-0031.json and workspace/ (the generated repository)
```

Commit subjects follow `<scope>(<project>): <action> <id>`, so `git log` reads as the audit trail of the project.

### The dashboard

`masterba serve` runs the API and web app in one process. Users are local accounts (PBKDF2 hashes, signed session cookie); the three roles (viewer, approver, admin) are read from the users file on every request, and a user sees only the projects they own or that were shared with them. State-changing calls need an `X-MasterBA` header, and the CSP allows no inline script or style. Stage runs and propagation are background jobs, one per project. The server calls the same library functions as the CLI, so git history is identical either way, and model keys come from the server environment and never reach the browser.

## Status

Everything above is implemented, from the intake to the generated system. What has been shown with real models, and what has not:

- **Documents.** A full live run of `tests/fixtures/intake/timesheet_ja.md` reached `done` in every stage with `kr/claude-opus-5.5` through a gateway (60 requirements, 67 SRS items, 55 design items, 148 UT cases; spec 11 section 10.3). That run predates the review gates.
- **Implementation.** A run on an HR system reached `done` on 2026-12-25 with 110 UT, 28 IT and 44 ST cases passing ([record](docs/live-runs/2026-12-25-impl-hrm-final.md)). It was resumed many times while the harness was being fixed, so its 35 million tokens are not the price of a project of that size. The built-in reference project took 835,000 tokens for four slices (spec 47 section 7.3).
- **Templates.** Calibration has been tested only on synthetic samples. No real customer workbook has been tried.
- **UAT.** Templates for all eight document types exist, but nothing generates the UAT specification yet.
- **Knowledge base.** The evaluation set is too easy to rank embedding models (keyword search alone scores 1.0; spec 12 section 18).

What is planned next is in [docs/next-steps.md](docs/next-steps.md).

## Getting started

You need Python 3.11, [uv](https://docs.astral.sh/uv/), git, and for real runs an Anthropic-compatible API key or a signed-in Claude Code. Tests use the fake model and need no key. Two things are optional:

- Chrome or Chromium, to draw the design diagrams as pictures in the workbooks. Without it the workbooks list the diagram sources.
- Docker, for the implementation phase only.

```bash
uv sync
uv run pytest        # offline; coverage must stay at or above 80%
```

`uv sync` installs the `masterba` command inside `.venv/`, not on your `PATH`. Either prefix every command below with `uv run` (`uv run masterba ...`) or install it once as a tool with `uv tool install --editable .`.

The key and the models are read from the environment only:

```bash
export ANTHROPIC_API_KEY=...            # required, unless every model is a claude-code: one
export ANTHROPIC_BASE_URL=...           # optional: an Anthropic-compatible gateway
export MASTERBA_MODEL=...               # writer model (default claude-sonnet-5-5)
export MASTERBA_QA_MODEL=...            # optional: separate, ideally stronger, QA model
```

A model named `claude-code:<model>`, for example `claude-code:sonnet`, runs `claude -p` with the Claude Code that is signed in on this machine and needs no API key (spec 42).

| Optional variable | Meaning | Default |
|---|---|---|
| `MASTERBA_TEST_MODEL` | tester of the design stages | the writer model |
| `MASTERBA_STRONG_MODEL` | implementation: architect, reviewer, design reader, decision agent | the QA model |
| `MASTERBA_LIGHT_MODEL` | implementation: the scout that picks files for a brief | the test model |
| `MASTERBA_IMPL_<ROLE>_MODEL` | pins one implementation role, e.g. `MASTERBA_IMPL_CODER_MODEL` | its tier |
| `MASTERBA_REQUEST_TIMEOUT` | seconds a request may wait | 600 |
| `MASTERBA_REQUEST_DEADLINE` | seconds a whole answer may take | 900 |
| `MASTERBA_MAX_TOKENS` | output tokens per call | 32000 |
| `MASTERBA_RATE_LIMIT_RETRIES` | retries after a rate limit or an outage | 3 |
| `MASTERBA_PROMPT_CACHE` | `off` for a gateway that refuses prompt cache marks | on |
| `MASTERBA_CLAUDE_BIN` | the Claude Code command | `claude` |
| `MASTERBA_EMBED_MODEL` | embedding model of the `rag` extra | `BAAI/bge-m3` |
| `MASTERBA_CHROMIUM` | browser that draws diagrams | found on the machine |
| `MASTERBA_TRANSCRIPT_DAYS` | days transcripts are kept | 30 |
| `MASTERBA_LIMIT_SESSION_TOKENS`, `MASTERBA_LIMIT_WEEKLY_TOKENS` | default token limits per dashboard user | none |
| `DOCKER_HOST`, `MASTERBA_SANDBOX_CA_FILE` | Docker of the sandbox; extra CA file for its image build | local Docker; none |

A failed model request escalates the run instead of crashing it, so `--resume` continues it. For a large intake raise the timeout, the deadline and the output tokens.

### Running the stages

`--root` is the git work tree that holds `projects/` and `templates/`; it defaults to the current directory.

```bash
masterba --root ~/masterba-work doctor --init    # once: an empty folder becomes a git work tree with templates
cd ~/masterba-work && masterba doctor            # prints each check and how to fix a failing one
masterba init-project --project PRJ-001 --language ja
masterba run brd    --project PRJ-001 --input intake.txt   # or .md, .docx, .xlsx, .pdf
masterba review approve --project PRJ-001 --stage brd --by alice     # review gate (spec 15)
masterba run srs    --project PRJ-001
masterba review approve --project PRJ-001 --stage srs --by alice
masterba run basic  --project PRJ-001            # basic design + IT/ST specs
masterba review approve --project PRJ-001 --stage basic --by alice
masterba run detail --project PRJ-001            # detail design + UT specs
masterba review approve --project PRJ-001 --stage detail --by alice
```

A new project has review gates: each stage stores its documents `in_review`, and the next stage
refuses to start until a person approves the phase. `masterba review status --project PRJ-001` shows
where each phase stands. To send a phase back instead, reject it with comments; a writer and QA team
writes the next version for another review:

```bash
masterba review reject --project PRJ-001 --stage srs --by alice \
  --comment "DOC-SRS-0001#item.12: Split this into two obligations." \
  --comment "Use the glossary term 受注 throughout."
```

`init-project --no-review-gates` runs the stages back to back, as scripted runs need. On the dashboard,
a phase in review shows Approve and Reject on its card.

Use `--model`, `--qa-model` and, for the design stages, `--test-model` to pick a model for each role. `init-project --rounds basic=6` gives one stage more rounds than the default.

A new project stops a run at 100,000 tokens. That is enough for a small intake; for a larger one pass `init-project --team-token-budget 400000` (or `--unlimited-token-budget`), or change the budget in the project settings of the dashboard.

A run that escalates keeps its last validated drafts in `runs/RUN-####/checkpoint.json` (not committed). Continue it instead of starting over:

```bash
masterba run basic --project PRJ-001 --resume RUN-0004 --rounds 2
```

A run that waits for a customer answer (`waiting_for_input`) is resumed the same way once its questions are answered. It refuses when the upstream document changed since the run, or when the target document already exists.

### Changing a requirement

```bash
masterba dr new --project PRJ-001 --trigger requirement_change \
  --description "Password reset by SMS too." --item REQ-0002
masterba dr approve   --project PRJ-001 DR-0001 --approver alice --decision "ok"
masterba dr propagate --project PRJ-001 DR-0001   # revises the affected documents
masterba dr diff      --project PRJ-001 DR-0001
```

`dr propagate` takes several ids, or `--all-approved`. The other subcommands are `from-run`, `reject`, `close`, `list` and `show`.

### Building the system

The implementation phase needs Docker and an approved detail design. The first build of a stack image downloads a large base image.

```bash
masterba sandbox check                     # can Docker be reached?
masterba sandbox stacks                    # nestjs-react, fastapi-react
masterba sandbox build nestjs-react        # optional: `run impl` builds it when it is missing
masterba run impl --project PRJ-001 --stack nestjs-react   # --option frontend=none for a backend only
masterba run impl --project PRJ-001 --resume RUN-0005      # after a stop
masterba impl-check --project PRJ-001      # types, lint, tests and gates on the code; no model call
masterba impl-estimate --project PRJ-001   # low and high tokens from the test cases and earlier runs; no model call
masterba export code-report --project PRJ-001
```

The printed summary of a run gives its `tokens` as new input, input read from the cache and output, for the run and per model; with a price table in `.masterba/prices.json` (a price may give `cache_read`) the run report adds what the run cost. A stopped run prints a `stop_reason` and an `advice`. Its token budget is `impl_token_budget` in `project.json` (default 3,000,000). The run can also keep limits of its own (spec 55, none by default): `impl_slice_token_limit` for one slice, `impl_slice_average_limit` for the average of the last `impl_slice_average_window` slices (default 3) and `impl_system_token_limit` for the system step. A running run reads all of them again before every model call, so a limit raised in `project.json` applies at once; a stopped run goes on when resumed. Commit the file when you change it. Check with `impl-check` what still fails before you pay for a resume.

To stop a run cleanly, ask it to stop at its next safe point (before the next slice, or before the next fix or review of the system step) instead of killing it:

```bash
masterba run stop --project PRJ-001            # --cancel withdraws the request
```

Once the project has code, a change goes through a Decision Record: propagate it to the documents, then re-run only the slices it affects:

```bash
masterba run impl --project PRJ-001 --resume-from-dr DR-0014
```

The generated repository is `projects/PRJ-001/code/workspace/`. Its own README says how to start it. In a dashboard project the 実装 tab does the same and offers the code as a zip.

To try the phase without paying for the documents, create the reference project, a small finished design (no model call), and build that:

```bash
masterba reference-project --project PRJ-900
masterba run impl --project PRJ-900 --stack nestjs-react
```

### Exports and checks

```bash
masterba export changes   --project PRJ-001        # 変更管理台帳
masterba export questions --project PRJ-001        # QA管理表
masterba export document  --project PRJ-001 --doc DOC-SRS-0001 --format md
masterba quality          --project PRJ-001 --out quality.md   # figures, style findings, review form
masterba guard scan       --project PRJ-001        # secrets and personal data in the stored files
```

### Calibrating a company template

```bash
masterba template calibrate sample.xlsx --company ACME --type BRD
masterba template show      --company ACME --type BRD
masterba template set       --company ACME --type BRD --sheet 要件一覧 --col F --field source_ref
masterba template preview   --company ACME --type BRD
masterba template check     --company ACME --type BRD
masterba template confirm   --company ACME --type BRD --by alice
```

To use a set in a project, look at what it covers and switch; documents in draft or review are rendered again, approved versions keep their workbook:

```bash
masterba template sets
masterba project coverage     --project PRJ-001 --template ACME
masterba project set-template --project PRJ-001 --template ACME
```

`template share` and `template clone` manage who may use a set; `template markdown` stores a company's own Markdown template.

The repository ships a sample company, `sample-sier`, with seven confirmed templates in the usual Japanese SIer layout (cover sheet, revision history, document-info block, list sheet). `scripts/make_sier_samples.py OUTDIR` regenerates the sample workbooks they were calibrated from. A ready-made Japanese intake, `tests/fixtures/intake/hrm_employee_ja.txt` (a small HR management system), runs against it:

```bash
masterba --root work init-project --project PRJ-001 --company sample-sier --language ja
masterba --root work run brd --project PRJ-001 --input tests/fixtures/intake/hrm_employee_ja.txt
```

A larger example for a full run, `tests/fixtures/intake/timesheet_ja.md` (a timesheet system for a 200-person offshore developer: entry, PM approval, PMO reports), goes from BRD to Detail Design:

```bash
masterba --root work init-project --project PRJ-002 --language ja --no-review-gates --unlimited-token-budget
masterba --root work run brd    --project PRJ-002 --input tests/fixtures/intake/timesheet_ja.md
masterba --root work run srs    --project PRJ-002
masterba --root work run basic  --project PRJ-002
masterba --root work run detail --project PRJ-002
masterba --root work question list --project PRJ-002   # what the stages asked the customer
```

An intake of this size (60 requirements, 67 SRS items) needs higher request limits for the design tester calls; the recorded run (spec 11 section 10.3) used `MASTERBA_REQUEST_TIMEOUT=1800` and `MASTERBA_MAX_TOKENS=32000`, and 421,345 tokens in all. Set `MASTERBA_REQUEST_DEADLINE` at least as high as the timeout.

### Customer questions and the knowledge base

```bash
masterba question list   --project PRJ-001 --status open
masterba question answer --project PRJ-001 Q-0004 --by alice --text "Partial deliveries: at most three."
masterba kb add    --project PRJ-001 --by alice glossary.md standards.xlsx
masterba kb search --project PRJ-001 "受注"
masterba kb list   --project PRJ-001
```

An answer becomes an approved clarification Decision Record and reaches every later model call. Documents that already exist change only when that record is propagated (`dr propagate --all-approved`), unless the project propagates automatically. When QA keeps objecting to a point you have settled, answer that objection with `--waive` (or tick "Accept the draft as it is" on the dashboard): the resumed run no longer blocks on it (spec 13 section 6.1). For vector search as well as keyword search, install the extra and download the model once: `uv sync --extra rag`, then `masterba kb setup`.

### Dashboard

![A phase in review: the document as sheets, with approve and reject](docs/images/documents-review.png)

```bash
masterba user add alice --role admin          # roles: viewer < approver < admin
masterba user limit --default --session 200000 --weekly 2000000   # optional token limits
masterba serve --port 8000                    # then open http://127.0.0.1:8000
```

Users are stored in `.masterba/`, which git ignores. Each user sees only the projects they own or that were shared with them (Members tab); an approver can create projects. Every model call of a dashboard job counts towards the user's 5-hour and weekly token limits, shown under Usage; an admin manages users and limits under Users, or with `masterba user role|password|limit|usage` and `masterba access show|owner|share|unshare`. The project overview opens with the workflow strip; a phase in review shows Approve and Reject with comments, and the next stage's Run button waits until the phase before it is approved. The web app is in Japanese by default; the account menu switches to English.

| Tab | Use it to |
|---|---|
| 概要 Overview | see the next step, the V-model and the phases; run, approve or reject; project settings at the bottom |
| 成果物 Documents | read documents as sheets, compare versions, download Excel or Markdown, read the intake |
| 顧客確認事項 Questions | answer or withdraw what the agents ask |
| 変更管理 Decision Records | propose, approve and propagate changes; export the register |
| トレーサビリティ Traceability | follow a requirement to its tests, or see what a change reaches |
| 実装 Implementation | pick the stack, start or resume the build, read code, test results and the decisions MasterBA made |
| 実行履歴, ナレッジ, メンバー | runs and history, reference files, sharing |

Administrators also get a dashboard of usage, cost and delivery status, all projects, users and the audit log (`masterba audit` on the command line). ⌘K or Ctrl+K opens the command palette.

### Docker Compose

The image holds the code; your work tree stays on the host, so it remains a git repository you can open.

```bash
cp .env.example .env                                   # put the key here; .env is gitignored
docker compose build
docker compose run --rm masterba doctor --init         # prepares ./work (MASTERBA_WORK to change it)
docker compose run --rm masterba user add alice --role admin
docker compose up -d                                   # dashboard on http://127.0.0.1:8000
```

A first example from the CLI, with a file placed in `./work/examples/`:

```bash
docker compose run --rm masterba init-project --project PRJ-001 --language ja
docker compose run --rm masterba run brd --project PRJ-001 --input /work/examples/order_portal.txt
docker compose run --rm masterba review approve --project PRJ-001 --stage brd --by alice
docker compose run --rm masterba run srs --project PRJ-001
docker compose run --rm masterba review status --project PRJ-001
```

The workbooks appear in `./work/projects/PRJ-001/xlsx/` on the host. `docker compose down` stops the service and keeps `./work`.

The port is published on 127.0.0.1 only; the dashboard has local accounts and no TLS, so think twice before exposing it. A gateway running on the host is reached from the container as `http://host.docker.internal:<port>`. Commits are authored as `GIT_AUTHOR_NAME` / `GIT_AUTHOR_EMAIL` from `.env`; on macOS also set `UID` and `GID` there so files in `./work` belong to you. Design diagrams are drawn by a Chromium inside the image; `DIAGRAMS=0` leaves it out and saves about 350 MB. Build with `EXTRAS=rag` for vector search; the embedding model is downloaded once into the `model-cache` volume with `docker compose run --rm masterba kb setup`.

For the implementation phase set `DOCKER_HOST=tcp://sandbox-proxy:2375` in `.env` and start with the sandbox profile:

```bash
docker compose --profile sandbox up -d
```

The profile adds a proxy to the host's Docker that passes only the calls the sandbox needs. Whoever controls the Docker API controls the host, so leave the profile off when you do not use this phase. To serve a team over HTTPS, follow the [deployment runbook](docs/pilot/deployment-runbook.md).

## Development

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests                      # strict
uv run python -m masterba.schema_export    # after changing a model; a test fails on drift
uv run python -m masterba.rendering.shells     # after changing rendering/catalog.py; same for
uv run python -m masterba.rendering.md_shells  # the Markdown templates
uv run pytest -m "not slow and not live and not rag_eval and not sandbox" --no-cov   # quick loop
uv run pytest -m sandbox tests/impl         # the real Docker sandbox, needs Docker
(cd frontend && node --test)               # the web app
uv run pytest -m live                      # optional: live model test, needs a key
```

CI (`.github/workflows/ci.yml`) runs the quick job, the web app tests, the full suite with coverage, the sandbox tests and the image build on every pull request and on `main`; a change to `docs/` or `specs/` alone starts no run.

To understand how the system works, read [docs/architecture](docs/architecture/README.md): the layers, the data model and storage, the data flow of each stage, the control flow of the writer, QA and resume loops, change management, the interfaces and deployment, customer questions, the knowledge base, the phase review gates and the guardrails. [The code map](docs/architecture/11-code-map.md) has the notes per module. The web app has [its own README](frontend/README.md).

Development is spec-driven. A phase's `specs/NN-*.md` is written and approved before its code, and `specs/00-constitution.md` holds the binding conventions (toolchain, layout, id scheme, versioning, commit format). `docs/concept-design.md` and `docs/roadmap-phases.md` give the full design and the phase plan. New documents are written in English; the earlier Vietnamese documents (`docs/concept-design.md`, `docs/roadmap-phases.md` and specs 00 and 01) stay as they are.

## License

See [LICENSE](LICENSE).
