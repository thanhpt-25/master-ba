# Spec 38 — Revisions as patches: the designer and the tester change only what was sent back

Status: v0.1 (2026-12-05), approved by the owner ("làm cả hai, patch trước"). Sources: [05-basic-design-and-tests.md](05-basic-design-and-tests.md), [06-detail-design-and-tests.md](06-detail-design-and-tests.md), [35-qa-convergence.md](35-qa-convergence.md) (section 3 and the live results of section 6), [36-designer-gates.md](36-designer-gates.md), [37-early-stop.md](37-early-stop.md).

## Goal

The live run of 2026-12-05 (spec 35 section 6) finished Basic Design but used 612k tokens, twice the 300k target. Delta review never applied: every revision asks the designer and the tester for "a corrected, complete" document, so they rewrite all items, more than half of the item blocks change, and `delta_view` falls back to a full review. Rewriting also loses work: in an earlier run the item count went 8, 24, 17 and SRS coverage gained in one round was lost in the next.

From the second draft on, the designer and the tester return a **patch**: the items they change, the items they add, the items they remove. The code applies it to the previous draft. Unchanged items stay byte-identical, so delta review shows QA only what changed, and output tokens fall to the size of the fix.

## 1. The patch

A revision call (a writer call with a previous draft) uses a patch model instead of the draft model:

| Stage | Patch model | Fields |
|---|---|---|
| Basic Design | `BasicDesignPatch` | `replace: [{ref, item}]`, `add: [item]`, `remove: [ref]`, `answers`, `sections`, `diagrams` |
| Detail Design | `DetailDesignPatch` | same, with detail items |
| IT/ST tests | `TestPatch` | `replace: [{ref, case}]`, `remove: [ref]`, `add_it`, `add_st`, `exclusions`, `questions` |
| UT tests | `UnitTestPatch` | `replace: [{ref, case}]`, `remove: [ref]`, `add_ut`, `exclusions`, `questions` |

`ref` is the item's reference as the previous draft's view prints it (`DOC-BASIC_DESIGN-0001#item.7`, `DOC-TEST_ST-0001#item.12`). `answers`, `sections`, `diagrams`, `exclusions` and `questions` are optional: absent (`null`) keeps the previous list, a list (also empty) replaces it.

## 2. Applying a patch

`agents/patch.py` applies a patch deterministically: replacements by position, then removals, then additions at the end. A ref that names no item of the previous draft, the same ref twice, or a ref both replaced and removed makes the patch unusable: the call is treated like an answer that does not fit its schema (`LLMOutputError` with the call's tokens), so the loop sends the reason back and spec 37's gate stall counts it. After applying, the merged draft goes through the same salvage (spec 36), supplement, tidy hook and gates as a full draft.

Removing an item renumbers the items after it; delta review then shows those in full. This is accepted: removals are rare and the gate keeps coverage.

## 3. The request

The revision prompt keeps the previous draft's view and the feedback, and replaces "Return a corrected, complete design" by: change only what the feedback names; put changed items in `replace` with their ref, new items in `add`, items to delete in `remove`; leave out everything else; never repeat an unchanged item.

## 4. Configuration

`ProjectConfig.revision_mode: "patch" | "full"`, default `"patch"`; `"full"` keeps the behaviour of today. It is copied to `Team.revision_mode` like `qa_scope`. BRD and SRS writers are unchanged (they converge today; non-goal).

## Non-goals

No patch for the BRD/SRS writers, no change to delta review itself, no change to the checklists. The downgrade rule (`Team.settle`) is spec 39.

## Acceptance criteria

1. A designer revision in patch mode replaces, adds and removes items as asked; unchanged items are identical (`==`) to the previous draft's.
2. A patch naming an unknown ref, or one ref twice, is an unusable answer: its tokens are charged and the reason goes back to the writer.
3. The same holds for the IT/ST and UT testers, with refs routed to the right level by document id.
4. With patch mode, the second QA review of a design where one item changed shows the other items as `(unchanged)` lines (delta review applies).
5. `revision_mode = "full"` keeps today's requests and results; old `project.json` files load with `"patch"`.
6. `uv run pytest`, `ruff`, `mypy` pass; docs `04` and `11-code-map` describe the patch; schemas regenerated.
7. Live: Basic Design on the PRJ-001 copy, recorded in section 6 of this spec, with the token count against 612k and 300k.
