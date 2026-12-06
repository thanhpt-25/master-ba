# Spec 43 — Revision requests show what the revision is about

Status: v0.1 (2026-12-06), chosen by the owner ("Spec 43: rút gọn input khi sửa"). Sources: [35-qa-convergence.md](35-qa-convergence.md) section 3 (delta review), [38-patch-revisions.md](38-patch-revisions.md) section 6 (live results).

## Goal

Cut the input of revision calls. The live run of spec 38 section 6 spent 1.28M tokens in 3 rounds: patch mode and delta review worked, but each designer patch request was 166k to 171k characters and each tester patch request 266k to 276k, because the whole previous design, the whole design and the whole test set travel with every revision. A revision is about a few items; the rest only has to be named so that the writer does not touch it.

## 1. Focused view

`agents/focus.py` `focus_view(view, keep)` turns a document view (`design_view`, `detail_view`, `cases_view`, `unit_cases_view`) into a focused one:

- every item whose ref is in `keep` stays in full, with its facet lines;
- every other item becomes one index line, `<ref> (unchanged) <first 80 characters>`, as in the delta review;
- after the items, answers, exclusions and questions stay in full; each `Document sections:` line is cut to 120 characters; of `Diagrams:` only the title lines stay (the Mermaid source is left out);
- a note on top says that `(unchanged)` items and the shortened sections and diagrams are as before and must be left alone unless a reason names them (a patch keeps what it does not name; spec 38).

`worth_focusing(keep, total)` is true when `keep` is not empty and holds at most half of the items; otherwise the full view is used, as today.

## 2. Designer revisions (Basic and Detail, patch mode)

The refs of the designer's own document named in the feedback form `keep`. When worth focusing, `<previous_design>` is the focused view. The upstream context (SRS, BRD, Basic Design, sections, knowledge references) is unchanged.

## 3. Tester revisions (IT/ST and UT, patch mode)

The pipeline remembers the design each tester draft was written against (`stage.LastSeen`; lost on resume, which only means a full view once). On a revision:

- the design focus is the design items whose view changed since then, plus the design refs named in the feedback;
- the test focus is the test refs named in the feedback, plus every case that verifies an item of the design focus;
- `<previous_tests>` is the focused view of the test focus, and `<design>` / `<detail_design>` the focused view of the design focus plus every design item a focused case verifies, each when worth focusing.

Without a remembered design the tester gets the full views.

## Non-goals

No change to first drafts, to QA requests (spec 35 already focuses them), to full-revision mode, or to the upstream context. No change to what a patch may touch.

## Acceptance criteria

1. `focus_view` keeps the named items in full, indexes the others, keeps answers, cuts section lines and drops diagram sources; it falls back to the full view when nothing or more than half is named.
2. A designer patch revision whose feedback names 2 of 20 items sends those 2 in full and 18 index lines; a feedback with no item ref sends the full previous design.
3. A tester patch revision after a design change of 1 item sends that item, the cases verifying it and the cases named in the feedback in full, and the rest as index lines; without a remembered design it sends full views.
4. Full-revision mode and first drafts send the same requests as before.
5. `uv run pytest`, `ruff`, `mypy` pass; docs `04` and `11-code-map` describe the focused revision.
6. Live: Basic Design on the PRJ-001 copy with `claude-code:claude-sonnet-5-5`, recorded in section 6 of this spec against 1.28M (spec 38) and 300k.
