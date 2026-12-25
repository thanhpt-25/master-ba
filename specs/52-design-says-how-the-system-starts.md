# Spec 52: the design says how the system starts

Status: v0.1 (2026-12-25). From the review of prompts, tools and harness that spec 51 started. Extends specs 04, 05, 33 and 44. Direction of the owner: true root cause first, a small targeted change, nothing that works today may regress, faults found where they are made.

## 1. What was found

The documents and runs of PRJ-001 (the archive of RUN-0025) were read again, without a model call.

| Finding | Evidence |
|---|---|
| The design names three roles and what they may do, and nowhere how they are written in data or how anybody gets an account | Basic Design v1 (27 items) and Detail Design v1 (32 items) hold no way to create an account. The decision agent added it piece by piece while code was written: DR-0129 (identifiers of the roles), DR-0131 (creating accounts), DR-0137 (identifier of the administrator), DR-0138 (the first account that may enter master data) |
| Data the functions need has no origin | The readiness review of the finished design listed 13 gaps: 2 on first accounts, 5 on data nobody can create or a state no operation reaches (a key of another system, a calendar, the layout of an import file, the state "sent back", deleted rows), 1 on a decision a test case contradicts, 2 on errors without a status or a body, 3 on settings without a name |

**Cause.** No prompt asks for it and no check looks for it. The writers are told to cover the SRS and to invent nothing, the SRS speaks of a system in use, and a reviewer compares the design with that SRS. The first reader who starts from an empty system is the readiness review (spec 47 section 4), after both designs and all test cases are paid for. A DR at that point goes through four documents.

PRJ-001 was written before the facets of spec 33. These ask for the errors of each item and for the status codes of an `api`; they still say nothing of roles, first accounts, start data or settings.

## 2. The rules

- **Basic Design** (`agents/basic-design.md`, rule 9). The system starts empty. When users have different rights, the item for sign-in or access control states each role with one identifier and its rights, and how the first account of each role comes to exist without a circle. Data that functions choose from or check against has an origin: an operation and the role that may use it, or start data. Every state has an operation that leads to it.
- **What the writer may decide.** Identifiers and the smallest arrangement that makes the stated functions usable are design decisions and are marked as such (設計判断). A role never gets a right the SRS does not give. Who may hold a right stays a question for the customer, and an open question is still never answered.
- **Detail Design** (`agents/detail-design.md`, rule 9). It carries all of this down with the same identifiers: the code values of the column, the processing step that creates start data and what happens when it exists already. A value that differs per installation has a setting name; a secret is never written as a value.
- **Checks `BD-10` and `DD-10`** (blocking, so that the writer gets them back) ask for the same and say that a system without sign-in needs no roles. They look at a whole draft (`whole_draft` in the checklist). The review of a revision (spec 07) leaves them out: it sees only the changed items, and a document written before this rule would be blocked for what the revision did not touch.
- **Errors without a status.** The stack conventions give the default status for each kind of error and the body the framework sends. They apply where the design says nothing. The readiness review reads the conventions, and what the stack fixes is no gap.

## 3. Decisions without items: no change

125 of the 132 questions of PRJ-001 were stored without a reference; 107 of these name an item of a draft in their text. `record_questions` drops it, because the draft is not stored and its numbers may change. The DR of the answer then reaches no document: 120 propagated DRs.

This is not changed here:

- The writers of the waiting run and of all later runs read every decision in force, so what they write follows it. What stays wrong is an older document above.
- Spec 49 section 2.2 compares all decisions with the design and the cases in one call before code is written. On real models it found the three contradictions known in PRJ-001, and the propagation corrected them.
- Giving such a DR the items above it would start a propagation for each answer. In a waiting run it would change the inputs of the run, and the run could not resume. The contradiction check alone cost about 95,000 tokens per call on PRJ-001.

Limit: a project that stops at its documents and never starts the implementation phase does not get the check of spec 49 section 2.2. If that is wanted, the same check can run once at the end of the Detail Design; it is one call per project, not one per answer.

## 4. Tests

- The prompts carry the rules; the checklists hold `BD-10` and `DD-10`, blocking and `whole_draft`.
- A stage review shows them to the reviewer; the review of a revision does not.
- Both stacks' conventions give the default statuses.

Not tested: what a real model makes of the rules. The next project run shows it; the number of readiness gaps by check is the measure (13 on PRJ-001).
