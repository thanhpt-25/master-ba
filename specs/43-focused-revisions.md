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

## 6. Live results (2026-12-06)

RUN-0030, Basic Design of the PRJ-001 copy (`timesheet_ja.md`), all three roles on `claude-code:claude-sonnet-5-5`, specs 35 to 43, `team_max_rounds` 6. Compared with RUN-0029 (spec 38 section 6), which had specs 35 to 42.

| | RUN-0029 (spec 38) | RUN-0030 (spec 43) |
|---|---|---|
| Outcome | escalated on budget after 3 rounds | **done** after 3 rounds |
| Tokens (12 vs 11 calls) | 1,278,670 | 1,186,051 |
| Wall time | 22 min | 22.5 min |
| Customer questions created | 11 | 0 |
| Issues raised / resolved | 18 / not all | 11 / 11 |

Revision request sizes (characters); every revision carried the focus note:

| Call | RUN-0029 | RUN-0030 | `(unchanged)` lines |
|---|---|---|---|
| designer patch, round 2 | 166k to 171k | 90,583 | 39 |
| designer patch, round 3 | 166k to 171k | 88,371 | 40 |
| tester patch, round 2 | 266k to 276k | 204,132 | 95 |
| tester patch, round 3 | 266k to 276k | 142,273 | 140 |

Designer revisions are 47% smaller and tester revisions 25% to 48% smaller. First drafts are unchanged (design 72k, tests 156k characters), as the non-goals say. QA requests: round 1 design 157,670 and tests 257,956; round 2 (delta) 93,927 and 122,010; round 3 (delta) 74,495 and 97,606.

Spec 39: blockers in round 1 on BD-05/BD-08 (items 16, 22, 23) and TS-01/02/03 (IT items 3, 40, 49, 67, 77) were all fixed by round 3; 18 late findings were downgraded to advisory (7 design: BD-02/05/07/09; 11 tests: TS-01/02/03).

Reading: this is the first Basic Design run with a strong model that reaches `done`. The 300k target is not met. The token count from the Claude Code CLI includes cache reads, so it overstates billed input; the fixed part of each request (first drafts and the round 1 reviews, about 640k characters) now dominates. Next candidates, not approved: count cache reads apart in `ClaudeCodeLLM`, and shrink first-round QA input.
