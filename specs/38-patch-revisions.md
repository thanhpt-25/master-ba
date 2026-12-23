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

## 6. Live results (2026-12-06)

Basic Design of PRJ-001 (copy reset to 40698d9, `team_max_rounds` 6, `revision_mode` patch), main with specs 35 to 42. All three roles used `claude-sonnet-5-5` through the signed-in Claude Code CLI (spec 42), because the local gateway had no working strong model (`gpt-6-luna` gone, `gpt-5.6-luna` out of quota, `gemini-3.5-flash-lite` approved everything with 0 issues and is not usable as QA). The earlier 612k run used `gpt-6-luna`, so the two runs are not strictly comparable.

- **Outcome:** escalated after 3 rounds in 22 minutes on the spec 37 budget check (`1,278,670 + ~146,933 > 1,300,000`). Nothing failed in the backend: 11 calls, no CLI errors, no 429.
- **Patch mode works:** after the first full drafts, all 3 designer revisions and both tester revisions were patches.
- **Delta review works:** round 2 QA requests carried 36 (design) and 137 (tests) `(unchanged)` lines and were 40 to 55 % smaller than round 1 (design 157k to 96k characters, tests 270k to 119k).
- **Tokens did not go down:** 1.28M tokens in 3 rounds against 612k in 5. The count is real input (input + cache creation + cache read of the CLI, about 1.9M characters of prompts), not overhead. Patch mode saves output, but the input is dominated by context that every call repeats: a designer patch request was 166k to 171k characters (the first draft request was 72k) and a tester patch request 266k to 276k (the first 153k), because the whole design and the whole test set travel with every revision.
- **QA quality:** Sonnet's reviews were substantive. 18 issues raised (13 resolved), 11 customer questions Q-0053 to Q-0063 (within the spec 35 budget), 4 late blockers kept by spec 39 (TS-03: expected results the design does not support, IT items 42, 58, 59, 60) and 15 downgraded to advisories.

Acceptance 7 is therefore met as a measurement, not as a saving: the 300k target is out of reach while revision requests resend the full documents. The next lever is the input of revision calls (send only the flagged items and what they trace to, and the design delta to the tester), not the output.

## 7. Citations in an `add` operation are dropped, not refused (2026-12-23)

Live finding (RUN-0037, TEST_UT propagation of DR-0131 on a copy): the writer put `kb_citations` in the fields of an `add` operation, the gate refused the operation ("fields ['kb_citations'] are assigned by the system"), the writer did the same three times and the run stopped with no gain, so the DR could never reach `propagated` and the Implementation run could not start.

A patch has no knowledge block, so a citation the writer sets cannot be checked, and the system assigns citations itself. An `add` operation therefore **drops** `kb_citations` from its fields and goes on; the item is created without citations. The other system fields (`item_id`, `status`, `test_id`, `level`) stay refused, because a wrong value there would change identity. An `update` that sets `kb_citations` stays refused (it would change checked data of an existing item).

Tests: an `add` with `kb_citations` creates the item with no citations and no error; an `add` with `item_id` is still refused.

A system field with a **blank** value (`null`, `""`, `[]`, `{}`) in an `add` or an `update` is ignored in both: the writer copies the shape of an item and sent `kb_citations: []` in every operation (103 times a round in RUN-0037). A non-blank value is handled as above (`add` drops `kb_citations`, `update` of it and any identity field stays refused). Test: an `update` that carries `kb_citations: []` next to a real change applies the change.
