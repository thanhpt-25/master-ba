# 5. Change management flow

Once a document exists, it is never regenerated and never overwritten: `run brd` refuses if
`DOC-BRD-0001` exists. A requirement or design change instead goes through a **Decision Record**
(DR). The DR names what changes, the system finds everything downstream of it, a person approves,
and then each affected document is revised into a new version. This document follows that path.

## 5.1 Lifecycle

```mermaid
stateDiagram-v2
    [*] --> proposed: dr new / dr from-run
    proposed --> approved: dr approve (impact stored)
    proposed --> closed: dr reject
    approved --> propagated: dr propagate (all documents done)
    approved --> approved: dr propagate (a document escalated or is waiting for an answer, rerun later)
    propagated --> closed: dr close
    closed --> [*]
```

| Status | Meaning | Who moves it |
|---|---|---|
| `proposed` | A change was described; impact analysis ran and the affected documents are listed | anyone with approver role, or the CLI |
| `approved` | A named approver signed the decision; the impact analysis was recomputed and stored | an approver (`--approver` and `--decision` are required, `--rationale` is recorded) |
| `propagated` | Every affected document has been revised (or found unchanged) | `dr propagate`, automatically on success |
| `closed` | Finished, or rejected | `dr close` after propagation, or `dr reject` before approval |

The project setting `propagation_mode` is `manual_gate` by default: no document changes until a person has
approved. In `auto` mode, approving a DR (or answering a question) starts propagation right away when the DR has affected documents (spec 07 section 5.1). (`auto_low_risk` exists in the model but no code uses it yet.)

Each transition is one commit of the DR file, for example `dr(PRJ-001): approve DR-0001`.

## 5.2 Creating a DR

```mermaid
flowchart TD
    A["masterba dr new<br/>--trigger T --description D --item X ..."] --> B["resolve each item<br/>TC id becomes its item ref;<br/>unknown id is an error"]
    B --> C{"item is a whole document?"}
    C -- yes --> E["error: name a requirement or an item"]
    C -- no --> D["analyse_impact"]
    D --> F["DR-#### proposed<br/>impacted_items, affected_documents"]
    G["masterba dr from-run --run RUN-####"] --> H{"escalated run?"}
    H -- no --> E2["error: only an escalated run needs a DR"]
    H -- yes --> I["collect item refs from the run's<br/>escalations, questions and last-round messages"]
    I --> J["new_dr with trigger clarification"]
    J --> F
```

| Trigger | Meaning | Direction of impact analysis |
|---|---|---|
| `requirement_change` | the customer changed a requirement | downstream |
| `design_change` | the design must change | downstream |
| `clarification` | an answer to an open question (also what `from-run` creates); may have no items | downstream |
| `defect` | a test or review found a fault | **both** directions, because the cause may lie upstream |
| `knowledge_change` | a cited reference file was replaced or removed ([document 8](08-knowledge-base.md)) | downstream |
| `review_feedback` | a phase was rejected with comments (5.7a) | downstream |
| `design_gap` | the decision agent settled a gap during an implementation run (spec 45) | downstream |

`dr from-run` turns an escalated stage run into a clarification DR: the run's unresolved reasons
become the description and the item references it mentions become the impacted items. It is the
bridge between "the team could not decide" and "a person decides, then the system propagates".

## 5.3 Impact analysis (no model)

`analyse_impact` walks the trace graph ([document 2](02-data-model-and-storage.md), section 2.4)
from each impacted item along trace edges only.

```mermaid
flowchart LR
    DR["DR names<br/>DOC-SRS-0001#item.3"] --> W["query_impact<br/>downstream"]
    W --> N1["DOC-BASIC_DESIGN-0001#item.2<br/>depth 1, realizes"]
    W --> N2["TC-ST-0003<br/>depth 1, tests"]
    N1 --> N3["DOC-DETAIL_DESIGN-0001#item.4<br/>depth 2, realizes"]
    N1 --> N4["TC-IT-0002<br/>depth 2, tests"]
    N3 --> N5["TC-UT-0007<br/>depth 3, tests"]
    N1 --> DOCS["documents touched: SRS, BASIC_DESIGN,<br/>TEST_ST, TEST_IT, DETAIL_DESIGN, TEST_UT"]
```

The result is two things: the **entries** (each node reached, with depth and link type) and the
**documents** to revise, sorted in V order:

`BRD`, `SRS`, `BASIC_DESIGN`, `TEST_IT`, `TEST_ST`, `DETAIL_DESIGN`, `TEST_UT`

A decision taken in a lower document can contradict the item above it, where no downstream link
leads. When propagation starts, the `conflict-checker` agent therefore reads the items above the
DR and the test cases that check them; a document with a statement that says the opposite is
added to the list (spec 49 section 2). A decision MasterBA took alone does not rewrite the BRD or
the SRS: that conflict becomes a customer question. The reviser is told the quote, and code sends its
patch back once while the quote is still there. In the same way a document goes back once when a
document above it got a new item that nothing in it names; the documents below are told the content
of new items, not only their ids.

A decision that names no item (an answer to a question without references) reaches no document at
all. Before any code is written, the design readiness review compares every decision in force with
the design and the test cases, and one DR carries out those that a document still contradicts, word
for word (spec 49 section 2.2).

That order matters: a document is revised after everything it depends on, so each reviser can see
what the documents above it have already changed.

The analysis runs twice: when the DR is created, to show the proposer the size of the change, and
again at approval. The approval run is stored in `decision-records/DR-####.impact.json`, because the
graph can have grown in between and the approver signs what was shown.

## 5.4 Propagation

`propagate_dr` revises the affected documents one after another. For every document it opens an
ordinary team run (trigger `DR-####`) and uses the same writer and QA loop as the BRD and SRS stages
([document 4](04-team-runtime-control-flow.md), section 4.2).

```mermaid
flowchart TD
    S["masterba dr propagate DR-0001"] --> CK{"DR approved and<br/>impact stored?"}
    CK -- no --> X["LifecycleError"]
    CK -- yes --> L["next document in V order"]
    L --> DONE{"already in the<br/>propagation file?"}
    DONE -- yes --> SKIP["reuse its outcome and,<br/>if revised, its change summary"]
    SKIP --> L
    DONE -- no --> R["revise the document (5.5)"]
    R --> OUT{"outcome"}
    OUT -- escalated --> STOP["stop; DR stays approved,<br/>a rerun resumes here"]
    OUT -- "unchanged or revised" --> REC["write progress to propagation.json<br/>one commit"]
    REC --> UPS["add this document's changes<br/>to the upstream summary"]
    UPS --> L
    L -- "no documents left" --> FIN["status propagated, one commit"]
```

Key properties:

- **Documents are processed in V order, one at a time.** The first escalation stops the whole
  propagation, because later documents would be revised against an upstream that did not settle.
- **A progress file makes it restartable.** After each document, `DR-####.propagation.json` records
  `{outcome, version, run_id}` in its own commit. Rerunning `dr propagate` skips documents already
  recorded and picks up at the one that escalated.
- **Upstream changes are passed down.** Each reviser receives the DR text and a summary of the
  changes already made above it (for example `DOC-SRS-0001 v2: DOC-SRS-0001#item.3 field_changed
  statement: 'old' -> 'new'`), so a design item changes consistently with the SRS item it realises.
- **The DR stays `approved` until every document is done.** Only then does it become `propagated`.

### Several DRs at once

`change/batch.py` `propagate_many` runs `propagate_dr` for several approved DRs in ascending id
order, in one call (spec 07 section 5.2): `masterba dr propagate DR-0001 DR-0003` or
`--all-approved`, `POST /drs/propagate` (one `propagate:DR-0001,DR-0003` job), and the
承認済みをまとめて反映 button on the 変更管理 page. Each DR behaves exactly as above. A DR that
escalates, waits for an answer or fails is reported and the batch goes on, but a later DR that shares
an affected document with it is `skipped` (`blocked_by`), so no document is revised on top of a
change that did not settle. The API's `stop` hook skips the rest once the user's usage limit is reached.

### One DR at a time per document

`propagate_dr` itself refuses a DR while an older DR (lower id) that shares an affected document is
still `approved` (spec 07 section 5.3, `change.propagate.check_order`), so the rule holds on every
path: a single `dr propagate` or `POST /drs/{id}/propagate` answers with "DR-0054 waits for DR-0053
... propagate DR-0053 first" and writes nothing; in a batch the DR is `failed` with that message; in
`auto` mode the approval or answer succeeds and returns `propagation_note` instead of starting a
job; `reject_phase` refuses before creating its `review_feedback` DR. Without it, a later DR could
revise a design on top of an SRS change that had not reached the design yet (seen live, 2026-11-29).

## 5.5 Revising one document

The model does not rewrite the document. It returns a **patch**, and code applies it.

```mermaid
sequenceDiagram
    participant P as propagate
    participant R as reviser
    participant G as patch gate
    participant Q as qa
    participant S as trace_store
    P->>R: DR text, current document, focus items, upstream changes
    R-->>G: RevisionPatch (operations, summary)
    G->>G: apply_patch in memory, any error returns to the reviser
    G-->>Q: patched view of the document
    Q-->>R: blocking issues (another round) or none
    Note over P,Q: the loop is run_writer_review, with the same limits as a stage
    P->>S: new version n+1, links, workbook
```

The reviser is the `document-reviser` prompt (skill `document-revision`). A patch is a list of
operations:

| `op` | Fields | Effect |
|---|---|---|
| `update` | `item_id`, `fields`, `reason`, `drops` | change named fields of an existing active item |
| `add` | `fields`, `reason` | append a new item; its number is the next free one in that document |
| `remove` | `item_id`, `reason`, `drops` | set the item's `status` to `removed`; it is not deleted |

The patch gate, `validate_patch`, runs `apply_patch` in memory and reports every problem at once:

- **System-assigned fields cannot be set by the model.** `item_id`, `status`, `test_id` and `level`
  are rejected on `add` (the system numbers new items and test cases), and `update` may not change
  those or `requirement_id`.
- **Only fields the item type has can be changed,** and an `update` must change at least one.
- **Only active items can be targeted, and each only once per patch.**
- **Every reference an item holds after the patch must point at an active node** of the project
  (or at an item the same patch adds).
- **Items the patch does not touch stay identical,** so the structural diff between versions shows
  exactly what the DR changed and the ID Stability Rule holds.
- **Nothing is dropped silently** (spec 07 section 4.2, `change/losses.py`). Every sentence an
  `update` deletes from a text field (one kept with a changed figure or a few changed words
  counts as kept: 70 % of its characters survive in order) must be quoted in that operation's
  `drops`, and a `remove` must name its item in `drops`; otherwise the gate sends the sentence
  back. Declared drops and the full removed item appear in the QA view. Seen live: a 3秒 to 2秒
  change lost the 50名 concurrency criteria and a test case, and a weak QA model let it through.
- **An empty patch is a valid answer.** The document is then recorded as `unchanged`, with no new
  version, and QA is not called.

A BRD patch also moves the requirement it belongs to: adding a BRD item creates the next `REQ-####`
(its `source_ref` is the DR id), changing its description updates the requirement's text, and
removing it marks the requirement `removed`.

When QA accepts, the document is written as version `n+1`:

1. new or updated requirements;
2. `add_document` with `version = n + 1` and status `draft`, which re-checks the ID Stability Rule;
3. the links the new content implies that are not stored yet (`missing_links`; links are never
   removed);
4. the new workbook, `xlsx/<type>/DOC-...v<n+1>.xlsx`;
5. the run record, `RUN-#### done`.

## 5.6 Reviewing the result

`masterba dr diff DR-0001 [--structural-only]` compares, for every revised document, version `n` with
`n+1` item by item (`diff/changes.py`). Each change is `added`, `removed` or `field_changed`, and is
classified:

| Classification | Meaning |
|---|---|
| `structural_change` | the meaning may have changed |
| `reworded_only` | long text whose normalised form is very similar to the old one, with the same numbers |

A changed number is always structural, even when the text is 99% the same (100 to 1000). With
`--structural-only` the reworded changes are hidden, so a reviewer can look at what matters first.
The dashboard shows the same comparison.

## 5.7 Answering a customer question

A question in the ledger is answered with `question answer`: it creates a `clarification` DR, approves it with the answer as the decision and the person who recorded it as the approver, and saves the question as answered with the DR's id ([document 7](07-customer-questions.md)). Propagation stays a separate step in `manual_gate` mode: until it runs, later stages know the answer as a confirmed fact, but documents that already exist do not contain it. A later DR on the same documents has to wait for it (5.4). If an earlier attempt left the DR half done, running the answer again reuses it.

## 5.7a Review feedback

Rejecting a phase in review creates and approves a DR with trigger `review_feedback`. Its
propagation stores each revised version `in_review` instead of `draft` and sets the rejected version
`superseded`; see [9. Phase review gates](09-phase-review-gates.md).

## 5.7b Bringing the change into the code

When the project has code, a propagated DR is applied with `masterba run impl --resume-from-dr DR-####` or the
button in the 実装 tab. Only the slices whose design items or test cases changed run again
([document 4](04-team-runtime-control-flow.md), section 4.8a).

## 5.8 When a stage run escalated

```mermaid
flowchart LR
    ESC["stage run escalated"] --> OPT{"what can be done?"}
    OPT --> R1["resume the run<br/>more rounds, same inputs"]
    OPT --> R2["dr from-run:<br/>a clarification DR"]
    R2 --> APP["approver decides<br/>and records the decision"]
    APP --> PRP["dr propagate"]
```

Resuming spends more rounds on the same problem. A clarification DR is for when the problem is not
rounds but an open fact; the approver's decision is recorded with the DR and becomes input to the
revision.
