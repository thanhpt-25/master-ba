# MasterBA architecture documents

These documents explain how MasterBA works as built: the parts, where data lives, how a document
travels from a customer's text to Excel workbooks, and which part decides what. They describe the
code as it is today (the Implementation phase of spec 44 included); planned work is in
[../next-steps.md](../next-steps.md).

| # | Document | Read it to learn |
|---|---|---|
| 1 | [System overview](01-system-overview.md) | what MasterBA does, its layers, and the rules that hold everywhere |
| 2 | [Data model and storage](02-data-model-and-storage.md) | the entities, the ID scheme, the files on disk, the git history, the trace graph |
| 3 | [Pipeline data flow](03-pipeline-data-flow.md) | how data moves through BRD, SRS, Basic Design, Detail Design and the implementation, and what each stage writes |
| 4 | [Team runtime control flow](04-team-runtime-control-flow.md) | who decides what inside a stage: writers, gates, QA, escalation, resume; the implementation loop is section 4.8a |
| 5 | [Change management flow](05-change-management-flow.md) | how a Decision Record finds the affected documents and rewrites them |
| 6 | [Interfaces and deployment](06-interfaces-and-deployment.md) | CLI, dashboard, background jobs, rendering and templates, security, containers, CI |
| 7 | [Customer questions](07-customer-questions.md) | how a point only the customer can settle is recorded, answered as a Decision Record and given back to the agents |
| 8 | [Knowledge base](08-knowledge-base.md) | how reference files are indexed, retrieved into prompts, checked by the citation gate and traced |
| 9 | [Phase review gates](09-phase-review-gates.md) | how a person approves or rejects each phase before the next one starts |
| 10 | [Sensitive-data guardrails](10-sensitive-data-guardrails.md) | how secrets and personal data are kept away from the model, transcripts, errors and shared templates |
| 11 | [Code map](11-code-map.md) | per module: state files, commit rules, governing spec and what the tests check |

## Suggested reading order

- **New to the project:** 1, then 3. Read the end-to-end diagram in 3 before anything else.
- **Fixing or extending a stage:** 3, then 4, then the stage's spec under [../../specs](../../specs).
- **Touching storage or IDs:** 2 first. The ID Stability Rule there is binding for every change.
- **Operating the system:** 6, then the README at the repository root.

## Terms used throughout

| Term | Meaning |
|---|---|
| Intake | The customer's raw text (`.txt`, `.md`, `.docx`, `.pdf` or `.xlsx`) that starts a project |
| Requirement (`REQ-####`) | One business need cut out of the intake, with a citation of the lines it came from |
| Document | A versioned deliverable (`DOC-<TYPE>-####`): BRD, SRS, Basic Design, Detail Design, or a test specification |
| Item | One numbered row of a document (`DOC-SRS-0001#item.3`) |
| Trace link | A directed edge between two ids, from the upstream thing to the downstream thing |
| Stage | One pipeline step that creates documents: `brd`, `srs`, `basic`, `detail`; `impl` builds the code |
| Team run (`RUN-####`) | One execution of a stage by writer agents and the QA reviewer; kept under `runs/` |
| Gate | A deterministic check written in code; it never calls a model |
| Escalation | A team run that stopped without an accepted result; nothing business-related is stored |
| Question (`Q-####`) | A point only the customer can settle, kept in the project ledger until a person answers it |
| Decision Record (`DR-####`) | An approved change request that is propagated to the documents it touches |
| Knowledge source (`KB-####`) | A reference file in the project knowledge base; its chunks are cited as `KB-####` + `#chunk.<n>` |
| Phase review (`REV-####`) | A person's approval or rejection of one phase; the next stage waits for it when review gates are on |
| Slice (`SL-##`) | One part of the system that the implementation builds test first and commits on its own |
| Code unit (`CODE-####`) | One generated source or test file, traced to the design items and test cases it carries |
| Sandbox | The throw-away Docker containers in which generated code is built and tested |
| Template | The Excel layout a document is rendered into; a default set ships with the repository |
| Work tree | The git repository MasterBA runs in (`--root`); every project lives inside it |

The original concept (in Vietnamese) is [../concept-design.md](../concept-design.md) and the phase
plan is [../roadmap-phases.md](../roadmap-phases.md). The binding conventions are in
[../../specs/00-constitution.md](../../specs/00-constitution.md).
