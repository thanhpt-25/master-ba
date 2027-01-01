# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project status

Phases 0 (scaffold), 1 (data contracts: models, `trace_store`, diff), 2 (Excel rendering) 3 (BRD walking skeleton), 4 (SRS, QA reviewer, team runtime) 5 (Basic Design + IT/ST tests, three-member team) 6 (Detail Design + UT tests, same loop) and 7 (change management) 8 (dashboard) and 9 (template calibration) are done (live reviews in spec 03/04/05 section 9; the Phase 5 live run has not reached `done` on the free gateway models). Phase 9 has only been verified on synthetic samples (no real customer workbook yet). Phase 10 (code generation) was a backlog spec, `specs/10-dev-extension.md`, now superseded by spec 44 (Implementation phase: a DDD/TDD agent team in a Docker sandbox; PRs 44.1 to 44.7 are built (44.7: a propagated DR re-runs only the affected slices, `masterba run impl --resume-from-dr`; the live runs are in `docs/live-runs/`, the final one reached `done`): contracts, sandbox and stacks, the architect with the red/green slice loop, the code gates with the review loop, frontend slices with the system step running IT against PostgreSQL and ST with Playwright, and the run report with results written back to the test specs, RTM columns and the Excel report, and the dashboard tab 実装 with its API and zip download). Phase 11 (hardening, `specs/11-hardening.md`), Phase 12 (local RAG, `specs/12-local-rag.md`), spec 13 (customer questions), spec 15 (phase review gates), spec 23 (multiple users, project isolation, per-user token limits), spec 24 (admin console: account life cycle, audit log, model prices, admin dashboard), spec 25 (design ledger UI refactor), spec 26 (Workspace look: project rail, command palette, V diagram) and spec 27 part A (Japanese SIer default templates and registers) and spec 28 (print-ready workbooks) and spec 29 phase 1 (template library: pick, share, switch) and spec 30 (sensitive-data guardrails) and spec 31 (Markdown documents: a Mermaid trace diagram, and sequence / screen flow / ER / wireframe diagrams drawn by the design agents) and spec 32 (Markdown templates per set, like the Excel ones) and spec 33 (design document depth: facets and item fields per design item, a depth gate, more upstream context) and spec 34 (diagrams drawn as pictures in workbooks with a local headless Chromium) are implemented; the full live run of `timesheet_ja.md` reached `done` in every stage (spec 11 section 10.3), before the review gates existed. Spec 45 (autonomous decisions: the team decides what a run produces) is being built: 45.4 (IT and ST run with a clock in the project's working hours, `ProjectConfig.time_zone` / `sandbox_clock`) and 45.3 (a gate refuses routes and role codes no document names, `impl/design_scope.py`) and 45.1 (a decision agent settles a design gap a run stopped on with a DR of its own, propagates it and re-runs, `impl/decision.py`, `pipeline/impl.run_impl_autonomously`; it never loosens access, money, personal data or working hours rules) and 45.2 (a slice that stalls with no gap is split once by the architect; every stopped run names one reason of section 4 with advice, `impl/stops.py`) and 45.5 (the run report, its workbook and the tab 実装 list the decisions made by MasterBA with their rationale) are done; spec 45 is complete. Spec 48 (UT quality gate 1: advisory rule UTQ-01 in the quality report, for English documents only, `quality/ut_gate.py`) is implemented. Spec 49 (from using the finished HRM system: a DR also reaches the documents above it that contradict it, a searched day is a day of the project's time zone, `.env.example` names every setting the code reads, the menu shows only what a role may open) is implemented. Spec 50 (generated applications show names instead of codes, from the design to the screen, and carry database migrations that the sandbox writes after IT and ST and that never drop stored data silently) is implemented; it has not run with real models yet. Spec 51 (the harness keeps what was paid for: no cut or empty answer counts as a pass, an outage is waited for, a design draft is kept when the tester fails, writers and reviewers get the full feedback and upstream text) is implemented. Spec 52 (the design says how the system starts: role identifiers, first accounts, start data and setting names are asked for and checked in the Basic and Detail Design) is implemented; it has not run with real models yet. Spec 53 (a change of the harness is tried on a recorded run before a paid one: `masterba run impl --resume RUN-#### --replay DIR` on a copy answers every model call from the transcripts of a later copy of the run, stops at the first call that differs, and reports how each request changed, `llm/replay.py`) is implemented. Spec 54 (an early fix of the IT and ST cases of a slice that leaves the same cases failing for the same causes is not paid for again; the cases go to the system step, `team/impl_early._prove`) is implemented; it has not run with real models yet. Spec 55 (the run keeps token limits per slice, for the average of the last slices and for the system step, reads them and `impl_token_budget` from `project.json` again before every model call, and stops at its next safe point when asked with `masterba run stop`, `impl/budget.py`) is implemented; it has not run with real models yet. Spec 56 (a run reports its tokens as new input, input read from the cache and output, per model, in the report's calls by `model`, the summary's `tokens` and the line of a green slice; with the work tree's price table the report adds `cost`, and a price may give `cache_read`, `impl/ledger.token_split`, `impl/report.run_cost`) is implemented. Spec 46 (UI design kit of the generated frontends: kit, conventions and the `ui` gate) is built except its screenshot review (46.3). Spec 47 (runs that fail early and spend once: preflight, design readiness, early IT and ST, `impl-check`, the reference project) is built. The plan to make it production ready (benchmark, convergence and scale, deliverable fit, operations, governance, pilot; specs 16 to 21) is `docs/next-steps.md`. Conventions (toolchain, repo layout, ID scheme, ID Stability Rule, document versioning, commit format) are binding and defined in `specs/00-constitution.md` — read it before adding code.

## Commands

Python env is managed with `uv` (Python 3.11, `.venv/`):

```bash
uv sync                          # install deps + dev tools
uv run pytest                    # all tests; coverage report is on by default, fails under 80%
uv run pytest tests/trace_store/test_store.py::test_add_requirement_commits_and_rejects_reuse   # single test
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests            # strict mode
uv run python -m masterba.schema_export   # regenerate schemas/*.schema.json after changing a model
uv run python -m masterba.rendering.shells # regenerate templates/default/* after editing rendering/catalog.py
uv run python -m masterba.rendering.md_shells # regenerate templates/default/*.md (Markdown templates) too
uv run pytest -m sandbox tests/impl          # the real Docker sandbox of spec 44 (needs Docker)
uv run masterba --root DIR reference-project --project PRJ-002   # after `doctor --init`: small finished design to try the implementation phase on; no model call
uv run masterba --root COPY run impl --project PRJ-001 --resume RUN-0005 --replay LATER/projects/PRJ-001/runs/RUN-0005/transcripts   # spec 53: no model call, report in runs/RUN-0005/replay.json
```

## Architecture (current state)

The detailed notes per module (state files, commit rules, governing spec, what tests check) are in `docs/architecture/11-code-map.md`; read the entry before changing a module and update it with the change. The flows are explained in `docs/architecture/` (start at its `README.md`). Index of `src/masterba/`:

- `models/`: frozen Pydantic v2 models, the single source of truth; `schemas/*.schema.json` are generated (`schema_export`) and a test fails on drift.
- `trace_store/`: file store under `projects/<id>/`; one business action is one git commit (`commit_paths`, commit lock, `acting_as` author); `add_document` enforces the ID Stability Rule; `graph.py` walks trace links (impact, RTM).
- `rendering/`: JSON to `.xlsx` (and to Markdown with Mermaid through `<TYPE>.md` templates, `markdown.py` / `md_template.py`, specs 31 and 32) without a model; `catalog.py` defines the default templates and `shells.py` / `md_shells.py` regenerate `templates/default/` (a test fails on drift); byte-deterministic output; registers, preview, print finish.
- `llm/`: `LLM` protocol, `AnthropicLLM`, `FakeLLM` (every automated test uses it), `MeteredLLM`.
- `agents/` + `skills/`: writer agents per stage, the stage-neutral QA reviewer (checklists in `skills/qa-review/checklists/`), deterministic draft gates; prompts are `agents/*.md`.
- `team/`: the Phase Team runtime (`run_writer_review` for BRD/SRS, `design_test_loop` for Basic/Detail), checkpoints and resume.
- `pipeline/`: `run_brd`, `run_srs`, `run_basic_design`, `run_detail_design`, `run_impl`; ids are assigned in code and nothing business-related is written on escalation.
- `change/`: Decision Records, impact analysis, patches, propagation (single and batch).
- `questions/`: the customer question ledger and answers as clarification DRs.
- `review/`: phase review gates (`gates.py` for pipelines, `actions.py` for CLI and API).
- `knowledge/`: per-project knowledge base (extract, index, retrieve, citation gate, trace).
- `library/`: template sets (access, coverage, switch, clone); `calibration/`: sample workbook to company template.
- `guard/`: detection and masking of secrets and personal data.
- `quality/`: deterministic style lint and the quality report; `diff/`: structural diff by item id.
- `accounts/`: project access, usage ledger and limits, audit log, prices.
- `api/` + `frontend/`: FastAPI dashboard (`masterba --root DIR serve`) and the static ES-module web app (Japanese by default, `node --test` in `frontend/`); every action calls the same library functions as the CLI.
- `impl/` + `stacks/`: the Implementation phase of spec 44 (contracts, stack profiles with their scaffolds and conventions, the Docker sandbox, model tiers per role, the architect and its gate, the workspace rules); `impl/code_gates.py` and `impl/review.py` hold the code gates and the review rules; `team/impl_loop.py` runs the TDD slices (red, green, gates, review), `team/impl_system.py` the system step after the last slice (e2e writer, IT and ST in the sandbox, fixes by the coder) and `pipeline/impl.py` `run_impl` the stage (`masterba run impl`). `impl/report.py` builds the run report (`code/reports/RUN-####.json`), writes the results into the test specs and the RTM columns; `rendering/code_report.py` is the Excel report (`masterba export code-report`). The dashboard side is `api/routes_code.py` (stack, run as a job, runs, tree, file, slice diff, domain model, report, zip) with `api/code_view.py`, and the web tab `frontend/views/code.js`; `Settings.sandbox_factory` lets tests inject a `FakeSandbox`.
- `cli.py` (+ `cli_*.py`): `masterba init-project|run|dr|question|review|kb|template|project|guard|user|access|audit|export|quality|doctor|serve|sandbox|impl-check` (`export changes|questions|document|code-report`); exit code 3 means escalated. Live-model tests: `uv run pytest -m live` with `ANTHROPIC_API_KEY`.
- Containers: `Dockerfile`, `compose.yaml`; CI: `.github/workflows/ci.yml` (jobs quick, full, image, frontend).

## Intended purpose

Based on direction from the repository owner, this project will house a multi-agent system that generates and maintains Japanese-SIer-style V-Waterfall (IPA-defined) deliverables:

- Customer requirements → BRD (業務要件定義書) / SRS (システム要件定義書)
- BRD/SRS → Basic Design (基本設計書) + Basic Test Design (結合テスト仕様書 etc.)
- Basic Design → Detail Design (詳細設計書) + Detail Test Design (単体テスト仕様書)

Deliverables are Excel workbooks following per-company templates, defaulting to standard Japanese SIer templates when no company-specific template is specified. Changes to requirements or design must be tracked via a decision-record mechanism that propagates updates to dependent documents (traceability across the V-model).

How the system works as built is described in `docs/architecture/` (start at its `README.md`; `11-code-map.md` holds the per-module notes); update the matching document when you change a flow it describes. A full concept design for this agent system is tracked in `docs/concept-design.md`, and the phased implementation plan (spec-driven development: spec → plan → tasks → implement → validate per phase) is tracked in `docs/roadmap-phases.md`. Per-phase specs will live under `specs/`, starting with `specs/00-constitution.md`.

## Working in this repo

Documentation language: all new or updated docs and specs (`docs/`, `specs/`, this file) are written in English. The existing Vietnamese docs (`docs/concept-design.md`, `docs/roadmap-phases.md`, `specs/00-constitution.md`, `specs/01-data-contracts.md`) are intentionally kept in Vietnamese and are not to be translated; only new documents are written in English. When editing a Vietnamese doc, keep its language consistent. Japanese terms for document types (e.g. 基本設計書) stay as-is.

Development is spec-driven: no code for a phase lands before its `specs/NN-*.md` exists. If code and spec disagree, fix the spec first (separate commit). Update this file with real architecture notes once the agent/skill/MCP code exists.

Until then, treat any architecture description elsewhere (plans, artifacts, design docs) as proposed/draft, not implemented.
