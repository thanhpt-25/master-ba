# Spec 44 — UT quality gates

Status: v0.1 (2026-12-09), part 1 (gate 1) implemented; gates 2 to 4 specified as interfaces only. Sources: [06-detail-design-and-tests.md](06-detail-design-and-tests.md), [19-deliverable-fit.md](19-deliverable-fit.md) (quality report), [10-dev-extension.md](10-dev-extension.md) (code generation, backlog). Evidence: the study of group M3, course IT5440 (program analysis), Hanoi University of Science and Technology, 2026, which measured UT specifications produced by this tool on open-source projects (section "Evidence").

## Goal

A UT specification (単体テスト仕様書) is read by reviewers today, and it is meant to become the input from which an agent writes executable unit tests. A test that passes and covers the code may still catch nothing, and nothing checks whether a test written from the specification would catch a fault. This spec adds four gates along the path from the specification to a test that catches faults, each one cheap enough to run on every document, and each reporting to the person who can act on it.

| Gate | Question | Technique | Status here |
|---|---|---|---|
| 1 · specification | Does each UT case keep what the acceptance steps check? | trace to intake, deterministic rule | implemented (part 1) |
| 2 · wiring | Does the generated test run and pass on correct code? | sandbox run + static rules for known traps | interface |
| 3 · assertions | Does the test assert the specification, not the current code? | prompt rule + flag of edited tests | interface |
| 4 · fault detection | Does a passing test kill seeded faults? | mutation on a fixed sample, one repair round | interface |

## Evidence

The study ran the tool on 14 Gherkin features of two open-source projects of the Req2Test benchmark (python-docx, algorand-sdk) and labelled 415 UT cases by hand with a five-label code book. Agents then wrote executable tests with and without the UT specification.

1. **The observed target is lost at the first step.** In the feature `v2indexerclient_paths` every acceptance step reads `Then expect the path used to be "<path>"`. The requirements extracted from it cite the `When` line only ("Users must be able to retrieve balances for a specified asset"); none of 30 requirements, 30 SRS items, 38 Detail Design items and 38 UT cases mentions a path. All 102 UT cases of the two `*_paths` features were labelled "cannot become a test of what the scenario checks".
2. **Passing is not enough.** On the 45 instances where the agent had the UT specification, averaged over two runs, 78.9% of the tests passed on correct code but only 46.7% killed every mutant of the benchmark; that gap is what gates 2 to 4 address. The confirmation run that measures gates 2 and 4 on 40 held-out instances is in progress (part 2 of this spec records its result).

## 1. Gate 1: acceptance targets kept (implemented)

`quality/ut_gate.py`, rule **UTQ-01**, advisory:

- `acceptance_targets(intake)` reads every line that starts with `Then` in an intake, removes quoted values and `<placeholders>`, and keeps the content words (lower case, three letters or more, without a short stop list, crudely stemmed). One word set per step.
- `lint_acceptance_targets(content, targets)` reports each **active UT** case whose expected result and steps share no word with any target set. The message names up to three targets.
- The quality report (`masterba quality`) runs the rule on each `TEST_UT` document, against every intake of the project, and lists UTQ-01 with the style findings. No model is called; nothing is blocked.

Measured on the 415 labelled cases (rule chosen after reading the labels, so this is fit, not validation): UTQ-01 reports 102 of the 107 cases labelled untestable, and 51 cases with other labels in four features. Treat a finding as a question to the reviewer, not as a verdict.

Limits: English Gherkin `Then` steps only. An intake without them (free text, Japanese) gives no target and no finding. Word overlap does not judge meaning: a case can name the target and still test something else.

## 2. Gate 2: wiring (interface)

Input: one generated test file per UT specification and the product code it targets. The gate runs the test in a sandbox on the correct code and applies static rules for traps seen in the study (for example a step binding that never runs, a test that patches the code under test). Rules may be expressed as configuration of an open-source static analyser rather than as code here. Output: pass, fail with log, or a static warning with the rule id. One repair request per warning. Depends on spec 10 (code generation) for where generated tests live.

## 3. Gate 3: assertions against the specification (interface)

The prompt for test generation states that the specification, not the current code, is the oracle, and that a test must not be edited to pass. The gate flags a test whose assertions changed between the first draft and the passing version. Not measured yet.

## 4. Gate 4: fault detection on a mutant sample (interface)

For each target, a fixed sample of mutants (at most 10, chosen by a hash of the target and mutant ids before any test is written) is run against a test that passed gate 2. A surviving mutant is reported with its location and diff; one repair round may add assertions; the same sample is scored again. The primary measure is the kill rate on mutants outside the sample, so that the feedback on the sample does not count as success. Part 2 records the confirmation run.

## Non-goals

No blocking gate in part 1. No change to the UT writer prompt, the QA checklists or the review gates of spec 15. No code generation (spec 10).

## Acceptance criteria

1. A UT case whose expected result and steps share no content word with any `Then` step of the intake gets UTQ-01; a case that names the target does not; removed cases and IT/ST cases are not checked; an intake without `Then` steps gives no finding.
2. `masterba quality` lists UTQ-01 for a `TEST_UT` document with such a case.
3. `uv run pytest`, `ruff`, `mypy` pass; `docs/architecture/11-code-map.md` describes the rule.
4. Part 2 (after the confirmation run): this spec records the measured effect of gates 2 and 4 with its source, and states whether gate 1 moves into the UT writer loop.
