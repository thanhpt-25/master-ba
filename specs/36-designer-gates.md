# Spec 36 — Designer gates that repair instead of reject

Status: v0.2 (2026-12-05), implemented. Sources: [05-basic-design-and-tests.md](05-basic-design-and-tests.md), [06-detail-design-and-tests.md](06-detail-design-and-tests.md), [19-deliverable-fit.md](19-deliverable-fit.md) (sections and diagrams), [33-design-depth.md](33-design-depth.md), [35-qa-convergence.md](35-qa-convergence.md).

## Goal

Spec 35 made QA converge, but the live run of 2026-12-05 (RUN-0025, PRJ-001 copy, `cx/gpt-6-luna` as designer) never reached QA: the run was escalated on designer gates alone. A gate that sends the whole draft back for a small defect costs a full designer round (a complete 50-item design) and the next draft tends to introduce a different defect. This spec makes the designer stage salvage what is usable and repair what is small, and reserves a rejection for what is really wrong.

## Evidence (RUN-0025)

1. **Structure slips.** Pydantic rejected drafts for `items.22.kind` = `'section'` (a prose section written as an item), `items.8.errors`, and `items.0.answers` (fields the writer invented on an item). The whole draft is lost although every real item in it was valid.
2. **Partial coverage.** For 50 SRS items the writer returned drafts of 8, 24 and 17 items. The gate "SRS items not realised by any design item: ..." is right, but the remedy (return the complete design again) asks the model for the thing it just failed to do.
3. **Optional parts fail the whole round.** An invalid diagram or section (wrong Mermaid header, source outside what the writer was given) is a gate error, so a missing optional part blocks a design that is otherwise acceptable.

## 1. Salvage a malformed draft

`BasicDesignDraft` and `DetailDesignDraft` get a before-validator `salvage` (shared in `agents/salvage.py`):

- An entry of `items` whose `kind` is `section`, with `key`, `body` and `sources`, is moved to `sections`; with another shape it is dropped.
- Keys an item does not define are removed from the item; an `answers` list found on an item is lifted to the top level `answers` when each entry has a `ref` and a `text`; other entries are dropped.
- Everything else is unchanged, so a draft that was valid stays byte-identical.

The repair happens while the draft is parsed and is not noted; what it moved or dropped is visible in the draft itself.

## 2. Optional parts are dropped, not fatal

A new designer hook `tidy_design` runs after the draft is accepted by the parser and before `gate_design`. Each section and each diagram is validated alone with the same validators as before; one that fails is dropped and named in an advisory note ("diagram 'X' dropped: ..."). The gate then sees only valid parts. Depth, coverage, naming and language errors stay gate errors: they concern the required content.

## 3. Supplement instead of redo

After a designer call, if SRS items (Basic) or Basic Design items (Detail) are not covered, the writer function makes **one** supplement call that shows only the uncovered items (plus the names of the items already written, to avoid duplicates) and asks for the items that cover them. The returned items are appended to the draft; sections, diagrams and answers of the supplement are ignored. Token use of both calls is charged together. If the supplement call fails or still leaves items uncovered, the gate reports them as before, so the existing repair loop applies.

## Non-goals

No change to the checklists, the question budget or the ledger. No retry with another model. No relaxing of the depth gate.

## Acceptance criteria

1. A draft with a `section` entry in `items`, an item-level `answers` or an unknown key parses, with the section moved and the answers lifted; a clean draft parses to the same value as before.
2. An invalid diagram or section is dropped with an advisory note and does not fail the gate; an invalid item still does.
3. A first draft covering part of the SRS is completed by one supplement call; the merged draft passes the coverage gate; token use is the sum of both calls.
4. A supplement that fails leaves the original draft and the old coverage error.
5. `uv run pytest`, `ruff`, `mypy` pass; docs `04` and `11-code-map` describe the three steps.
6. Live: a Basic Design run on the PRJ-001 copy reaches the first QA review. Met on 2026-12-05: the draft passed the gate in round 1 and QA first ran in round 2; the run ended `done` (spec 35 section 6).
