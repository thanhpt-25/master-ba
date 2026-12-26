# 2. Data model and storage

MasterBA keeps no database. Every entity is a JSON file inside a git work tree, and every change
to those files is a commit. This document lists the entities, how they are named, where they live,
and how the trace graph is built from them.

## 2.1 Entities

```mermaid
erDiagram
    PROJECT ||--o{ INTAKE : has
    PROJECT ||--o{ REQUIREMENT : has
    PROJECT ||--o{ DOCUMENT : "has versions of"
    PROJECT ||--o{ DECISION_RECORD : has
    PROJECT ||--o{ TEAM_RUN : has
    REQUIREMENT }o--|| INTAKE : "cites lines of"
    DOCUMENT ||--o{ ITEM : contains
    ITEM }o--o{ ITEM : "trace link"
    REQUIREMENT }o--o{ ITEM : "trace link"
    DECISION_RECORD }o--o{ ITEM : impacts
    DECISION_RECORD ||--o{ TEAM_RUN : triggers
```

| Entity | Model (`models/`) | Meaning |
|---|---|---|
| Project | `ProjectConfig` | Settings of one project: company, document language, round limits, token budgets, propagation mode, review gates, masking, time zone of the test clock |
| Intake | plain text or Markdown | The customer's text (a Word, PDF or Excel file is converted), stored once and never changed |
| Requirement | `RequirementItem` | One business need: `source_ref` (intake lines), `text`, `category`, `status` |
| Document | `Document` | Metadata of one version of a deliverable: type, `version`, status, `template_id`, `content_ref`, `render_ref` |
| Item | `PayloadItem` subclasses | One numbered row of a document's content; see 2.3 |
| Trace link | `TraceLink` | `from_id`, `to_id`, `link_type` |
| Decision Record | `DecisionRecord` | A change request: trigger, description, impacted items, affected documents, status, approver |
| Team run | `TeamRun` | The summary of one stage execution: stage, trigger, status, rounds, issues, tokens, escalations |
| Question | `Question` | A point only the customer can settle, with its status and, once answered, the answer and the Decision Record that fixed it ([document 7](07-customer-questions.md)) |
| Code unit | `CodeUnit` in `CodeIndex` | One generated file: path, layer, design and test references, hash (spec 44) |
| Template | `TemplateDefinition` | An Excel layout: sheet map, cell bindings, validation rules |

## 2.2 Identifiers

All identifiers are strings with a fixed pattern (`models/ids.py`). Code assigns them; no model
output contains one.

| Entity | Pattern | Example | Unique within |
|---|---|---|---|
| Project | `PRJ-###` | `PRJ-001` | the work tree |
| Requirement | `REQ-####` | `REQ-0003` | a project |
| Document | `DOC-<TYPE>-####` | `DOC-SRS-0001` | a project |
| Item | `<DOC_ID>#item.<n>` | `DOC-SRS-0001#item.5` | a document |
| Test case | `TC-<LEVEL>-####` | `TC-UT-0007` | a project |
| Decision Record | `DR-####` | `DR-0002` | a project |
| Team run | `RUN-####` | `RUN-0005` | a project |
| Question | `Q-####` | `Q-0007` | a project |
| Knowledge source | `KB-####` | `KB-0001` | a project |
| Knowledge chunk | `KB-####` + `#chunk.<n>` | `KB-0001#chunk.3` | a source |
| Phase review | `REV-####` | `REV-0002` | a project |
| Code unit | `CODE-####` | `CODE-0012` | a project |
| Bounded context, element | `BC-##`, `BC-##` + `#<kind>.<n>` | `BC-01#aggregate.1` | a project |
| Slice of the implementation | `SL-##` | `SL-03` | a project |

`<TYPE>` is one of `BRD`, `SRS`, `BASIC_DESIGN`, `DETAIL_DESIGN`, `TEST_IT`, `TEST_ST`, `TEST_UT`,
`TEST_UAT`. `<LEVEL>` is `UT`, `IT`, `ST` or `UAT`.

**ID Stability Rule.** Once an ID exists it is never reused and never changes meaning. `add_document`
compares a new version with the previous one and raises `IdStabilityError` if an item is missing or
if a removed item comes back to life. Items are numbered by position inside their document in the
order the model returned them (`assign_ids`, `assign_basic_ids`), and later versions append new
numbers. This rule is what makes impact analysis trustworthy: a DR names `DOC-SRS-0001#item.3`, and
that reference means the same thing in every version.

## 2.3 Document content

A document is stored as `{"document": <Document>, "content": <payload>}` in one file. The payload
depends on the type:

| Document type | Payload | Item fields (besides `item_id` and `status`) |
|---|---|---|
| `BRD` | `BrdContent` | `requirement_id`, `title`, `description`, `scope` (in or out), `source_ref` |
| `SRS` | `SrsContent` | `requirement_id`, `kind` (functional or non-functional), `statement`, `acceptance_hint`, `derives_from` |
| `BASIC_DESIGN` | `BasicDesignContent` | `kind` (function, screen, interface, data entity), `name`, `description`, `realizes`, `facets` and `data_fields` (spec 33) |
| `DETAIL_DESIGN` | `DetailDesignContent` | `kind` (module, processing step, DB table, API), `name`, `spec`, `refines`, `facets` and `data_fields` (spec 33) |
| `TEST_IT`, `TEST_ST`, `TEST_UT` | `TestSpecContent` | per case: `test_id`, `level`, `precondition`, `input`, `steps`, `expected`, `verifies`; plus a list of `exclusions` (item reference and reason). After an implementation run a case also holds `last_result`, `run_id` and `run_at` |

The BRD, SRS and both designs also carry `sections` (background, constraints and the like, spec 19), and
the designs `diagrams` (spec 31).

`add_document` also checks that the payload fits the type, the version is exactly the previous
version plus one, `content_ref` is the conventional path, every item ID starts with the document's
ID, IDs are unique, and test cases have the level of their document.

## 2.4 Trace links

A trace link points from the upstream thing to the downstream thing. The table
lists what is stored in `links.json`. The graph adds `implements` and `tests` edges to the code units,
read from `code/index.json`. The enum also defines `verifies`, which nothing uses yet.

| Link | `link_type` | Created by |
|---|---|---|
| Requirement to BRD item | `realizes` | BRD stage |
| Requirement to SRS item | `realizes` | SRS stage |
| SRS item to Basic Design item | `realizes` | Basic Design stage |
| Basic Design item to Detail Design item | `realizes` | Detail Design stage |
| Design item to its IT case; SRS item to its ST case; Detail item to its UT case | `tests` | the stage that wrote the test document |
| Knowledge source to the item that cites it | `derives_from` | the stage that wrote the document |

```mermaid
flowchart LR
    REQ[REQ-0001] -->|realizes| BRDI["DOC-BRD-0001#item.1"]
    REQ -->|realizes| SRSI["DOC-SRS-0001#item.1"]
    SRSI -->|realizes| BDI["DOC-BASIC_DESIGN-0001#item.1"]
    SRSI -->|tests| STC[TC-ST-0001]
    BDI -->|realizes| DDI["DOC-DETAIL_DESIGN-0001#item.1"]
    BDI -->|tests| ITC[TC-IT-0001]
    DDI -->|tests| UTC[TC-UT-0001]
```

All links are in one file, `traceability/links.json`. Links are only added, never deleted, so the
history of what once realised what stays in git.

### The graph

`trace_store/graph.py` builds a `networkx` directed graph on demand from these sources:

- the nodes: requirements, documents, items and test cases (a test case ID `TC-...` is an **alias**
  of its item reference, so the graph has one node per test case);
- **containment edges** from each latest document to its items;
- **trace edges** from `links.json`;
- **code edges** from `code/index.json`: a design item to the code unit that implements it, a test case to
  its test file.

Queries (`query_impact`, `rtm`) walk only trace edges, never containment edges; otherwise changing
one item would appear to affect every sibling in its document. `query_impact(node, direction)`
returns every node reached downstream, upstream, or both, with its depth and link type.
`rtm(req_id)` returns every path from a requirement down to a test case: the requirements
traceability matrix.

## 2.5 Files on disk

A project lives under `projects/<project_id>/` inside the work tree. This is the layout after
running the document stages on a small intake; `code/` appears with the implementation:

```text
<work tree>/
├── .gitignore                    # contains .masterba/
├── .masterba/                    # dashboard state, not business data (gitignored)
│   ├── users.json                #   local accounts (PBKDF2 hashes)
│   ├── secret                    #   session signing key
│   ├── access.json, limits.json, prices.json, template_access.json   # sharing, limits, prices
│   ├── usage.sqlite3, audit.sqlite3   # token usage and the audit log
│   ├── uploads/                  #   intake files uploaded through the dashboard
│   └── jobs/<project>/<job>.json #   background job records
├── templates/
│   ├── default/<TYPE>.xlsx, <TYPE>.template.json and <TYPE>.md
│   └── companies/<company>/...   # calibrated templates (used only after <TYPE>.confirmed exists)
└── projects/PRJ-001/
    ├── project.json              # ProjectConfig
    ├── intake/leave_management.txt
    ├── requirements/REQ-0001.json ... REQ-0005.json
    ├── json/
    │   ├── brd/DOC-BRD-0001.v1.json
    │   ├── srs/DOC-SRS-0001.v1.json
    │   ├── basic_design/DOC-BASIC_DESIGN-0001.v1.json
    │   ├── detail_design/DOC-DETAIL_DESIGN-0001.v1.json
    │   └── test_it/, test_st/, test_ut/   # one TestSpecContent document each
    ├── xlsx/<type>/DOC-...v1.xlsx         # rendered workbooks, same version numbers
    ├── md/<type>/DOC-...v1.md             # the same as Markdown (spec 32)
    ├── diagrams/<key>.png                 # diagram pictures of the workbooks (spec 34)
    ├── traceability/links.json
    ├── decision-records/                  # DR-0001.json, DR-0001.impact.json, DR-0001.propagation.json
    ├── questions/Q-0001.json              # the ledger of customer questions
    ├── reviews/REV-0001.json              # phase approvals and rejections (spec 15)
    ├── knowledge/manifest.json            # knowledge sources; sources/, index/, .lock are gitignored
    ├── code/                              # Implementation phase (spec 44)
    │   ├── stack.json                     # StackChoice: the stack profile and its options
    │   ├── domain-model.json              # DomainModel: bounded contexts and their elements
    │   ├── domain-model.md                # the same as Mermaid class diagrams, plus the slice plan
    │   ├── slice-plan.json                # the slices and what each one builds
    │   ├── baseline.json                  # document versions the code was built from
    │   ├── index.json                     # CodeIndex: CODE-#### units (path, layer, trace refs, hash)
    │   ├── workspace/                     # the generated repository
    │   └── reports/RUN-0031.json          # test, coverage and gate results of one run
    └── runs/RUN-0005/
        ├── team-summary.json              # TeamRun (stage: a document type, or CODE for spec 44)
        ├── team-tasks.json                # task list of the run
        ├── mailbox.json                   # messages between roles
        ├── .gitignore                     # transcripts/ and checkpoint.json
        ├── checkpoint.json                # last validated drafts (gitignored, used by --resume)
        ├── calls.jsonl, stops.jsonl       # implementation: one line per model call, per stop (local)
        └── transcripts/                   # every model request and response (gitignored)
```

Version numbers are plain integers: a document written once is `v1`, and the first change makes
`v2` in a new file next to it. File names are `<DOC_ID>.v<version>.json` and `.xlsx`.

`document.status` is metadata about a version, not content: `draft` (written without review gates
or by a Decision Record), `in_review`, `approved` or `superseded`. Review actions change only that
field of a stored version (`set_document_status`) and render the workbook again, because it prints
the status; the `content` of a version never changes.

## 2.6 Git history as the audit log

Every store function that changes a file ends with `commit_paths(paths, message)`. It stages only
the files it wrote, and commits them only if something changed. The message format is
`<scope>(<project_id>): <action> <entity>`. A commit made for a signed-in dashboard user, by a
request or by a job that user started, has that user as author (`name <name@masterba.invalid>`)
and the server identity as committer (`trace_store.git.acting_as`, spec 23 section 10); the CLI
commits with the git identity of the person at the terminal. The sequence below is the start of the real history of a
project after the BRD stage:

```text
project(PRJ-001): create
intake(PRJ-001): add leave_management.txt
req(PRJ-001): add REQ-0001
...
doc(PRJ-001): create DOC-BRD-0001 v1
trace(PRJ-001): link REQ-0001 -> DOC-BRD-0001#item.1
...
render(PRJ-001): xlsx DOC-BRD-0001 v1
run(PRJ-001): RUN-0001 done
```

| Scope | Action | Written by |
|---|---|---|
| `project` | `create`, `update settings`, `template <set>` | `trace_store/store.py`, `library/switch.py` |
| `intake` | `add <file>` | `add_intake` |
| `req` | `add` or `update <REQ>` | `add_requirement`, `update_requirement` |
| `doc` | `create <DOC> v<n>` | `add_document` |
| `trace` | `link <from> -> <to>` | `add_trace_link` |
| `render` | `xlsx <DOC> v<n>` | `render_to_project` |
| `run` | `<RUN> done` or `escalated`, with ` (resumed)` after a resume | `Team.finish` |
| `kb` | `add`, `replace`, `remove <KB>` | `knowledge/store.py` |
| `review` | `approve <phase> (...)`, `reject <phase> (...)`, `supersede <DOC> v<n>` | `trace_store/store.py`, `change/propagate.py` |
| `template` | `calibrate`, `edit`, `confirm`, `markdown <TYPE>`, `clone of <set>` (the scope names the set, not a project) | `calibration/store.py`, `library/` |
| `code` | `choose stack`, `domain model ...`, `checkpoint <RUN> <SL>`, `system tests <RUN>`, `implement <RUN>`, `change <RUN> for <DR>` | `pipeline/impl.py` |
| `question` | `add <Q>`, `answer <Q>`, `withdraw <Q>` | `trace_store/store.py` |
| `dr` | `create <DR>`, `approve <DR>`, `reject <DR>`, `close <DR>`, `propagate <DR>` (status becomes propagated), `propagate <DR> <DOC>` (progress after one document) | `change/lifecycle.py`, `change/propagate.py` |

A stage that finishes writes many small commits in a fixed order: requirements, document, trace
links, rendering, run record. A stage that escalates writes only the run record.

## 2.7 Reading the store from code

The functions the rest of the system uses are all in `trace_store/` and take a `ProjectStore`
(`root`, `project_id`, `path`):

| Need | Function |
|---|---|
| Open or create a project | `open_project`, `create_project` |
| Read a document and its payload | `get_document(store, doc_id, version=None)`, `latest_documents`, `document_versions` |
| Write a document | `add_document` (validates, then commits) |
| Requirements | `add_requirement`, `update_requirement`, `get_requirement`, `list_requirements` |
| Links and graph | `add_trace_link`, `get_trace_links`, `query_impact`, `rtm`, `known_nodes` |
| Decision Records | `add_decision_record`, `get_decision_record`, `list_decision_records`, `save_decision_record` |

Callers never build paths by hand; only the store knows the folder layout.
