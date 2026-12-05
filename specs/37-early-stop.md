# Spec 37 — Stop a run early when it is not getting closer

Status: v0.1 (2026-12-05), draft for the owner. Sources: [04-srs-qa-and-team-runtime.md](04-srs-qa-and-team-runtime.md), [11-hardening.md](11-hardening.md), [16-escalation-efficiency.md](16-escalation-efficiency.md), [35-qa-convergence.md](35-qa-convergence.md), [36-designer-gates.md](36-designer-gates.md).

## Goal

A run that cannot finish should stop after a few rounds, with its reasons, instead of spending the whole round and token budget. Today three paths keep a run going without progress:

1. **Repeated gate failures.** The only no-progress stop (spec 16) compares QA blockers. A designer or tester that fails the same deterministic gate round after round spends a full round each time (a complete 50-item design) until `team_max_rounds`. RUN-0025 of 2026-12-05 ended this way.
2. **QA blockers that churn.** The QA stop fires only when the set of blockers is *identical* to the previous review. A review that swaps one of ten blockers, or adds one, keeps the run going.
3. **Budget overshoot.** `Team.budget_exhausted` is checked before each step, so the last call may spend far more than what remains (a designer call can take 32k output tokens plus a large input).

## 1. Gate stall

Per role (`writer`, `designer`, `tester`), the loop counts consecutive drafts that fail the gate. When a role produces its **third** consecutive failing draft and that draft has **at least as many** gate errors as the first of the three, the run is escalated with `no progress: the <role> gate failed 3 times without fewer errors`, followed by the last errors. A draft that passes resets the count. An unusable answer (`LLMOutputError`) counts as a failing draft with one error.

## 2. QA stall

Besides the identical-set rule, the run is escalated with `no progress: QA blockers of the <artifact> did not go down in 2 reviews` when three consecutive reviews of the same artifact (the draft; or the design, or the tests) have blocker counts that never go down (b1 <= b2 <= b3, b3 > 0). Since `Team.settle` keeps later blockers within the first review's set, a level count means QA is swapping blockers, which the identical-set rule does not see. A review that is skipped (the tests review of spec 35 section 1.4) records nothing. Customer questions are not counted (they have their own budget, spec 35).

## 3. Budget before a call

Before a model call the loop estimates its cost as the tokens the same role used in its last call (no estimate before the first call). If `tokens_used + estimate > team_token_budget`, the run is escalated with `token budget would be exceeded (<used> + ~<estimate> > <budget>)` instead of making the call. The existing check after each step stays.

## Non-goals

No patch-mode revisions (writers returning only changed items); that is the next spec, after the live measurement. No change to the default round or token limits.

## Acceptance criteria

1. Three failing designer drafts with non-decreasing error counts escalate the run without a fourth designer call; a run whose error count goes down keeps going.
2. Three QA reviews of one artifact with blocker counts 2, 2, 2 (different sets) escalate the run; 3, 2, 2 does not.
3. A designer call whose last cost exceeds the remaining budget is not made; the run escalates with the budget message.
4. Every escalation keeps the checkpoint, so `--resume` with more rounds or budget continues where it stopped.
5. `uv run pytest`, `ruff`, `mypy` pass; docs `04` and `11-code-map` describe the stops.
