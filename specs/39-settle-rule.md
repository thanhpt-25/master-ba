# Spec 39 — Late blockers that matter stay blocking

Status: v0.1 (2026-12-05), approved by the owner ("làm cả hai, patch trước"). Sources: [11-hardening.md](11-hardening.md) (section 1.5, `Team.settle`), [35-qa-convergence.md](35-qa-convergence.md) (section 6, live results), [37-early-stop.md](37-early-stop.md), [38-patch-revisions.md](38-patch-revisions.md).

## Goal

Since spec 11 section 1.5 only the first review of an artifact may raise blocking issues; a blocking issue that appears later is downgraded to advisory. That rule made runs converge, but in the live run of 2026-12-05 it downgraded 28 issues, some of them real defects (a contradiction with an approved Decision Record, an authority range that disagreed with a DR). They ended in the run's advisory list and the accepted document kept them.

A late blocker is noise when QA simply noticed something new about text that did not change. It is a real finding when the writer's revision introduced it, or when it is a contradiction or a coverage gap that would make the document wrong. This spec keeps those blocking, within a cap, and leaves the rest as today.

## 1. What a later review may still block

In a review after the first of an artifact, a blocking issue that was not blocking before stays blocking when:

1. **its item changed** since the previous review of the artifact (the revision may have introduced it). The changed refs come from delta review (`Team.review_view`, spec 35): items whose view block differs from the previous review, and new items. Only the Basic and Detail stages have them; BRD and SRS keep the other rules.
2. **its check is marked `keeps_blocking = true`** in the checklist. These are the checks for coverage, contradiction and fidelity to the upstream or to confirmed facts: BRD-06, SRS-05, SRS-06, BD-01, BD-05, DD-01, DD-04, TS-03, UT-03 and every `*-KB` check.

At most **5** such late blockers are kept per review (`LATE_BLOCKER_CAP`), in the order QA reported them; the others are downgraded with the same note as today. Waived issues (spec 13 section 6.1) never block again, as before.

## 2. Unchanged

The first review of an artifact may block on anything. A late blocker on an unchanged item from an ordinary check is downgraded as today. Spec 37's QA stall and the identical-set rule still end a run that does not converge, so a QA that keeps raising late blockers stops the run instead of looping.

## Acceptance criteria

1. In a second review, a new blocking issue on an item that changed stays blocking; the same issue on an unchanged item is downgraded.
2. A new blocking issue from a `keeps_blocking` check stays blocking on an unchanged item.
3. With seven qualifying late blockers, five stay blocking and two are downgraded with the note.
4. A checklist without the flag loads with `keeps_blocking = false`; the flags of section 1.2 are set in the shipped checklists.
5. `uv run pytest`, `ruff`, `mypy` pass; docs `04` and `11-code-map` describe the rule.
