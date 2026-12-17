# Spec 45 — UT quality gates

Status: v0.2 (2026-12-15). Part 1 (gate 1) implemented. Part 2 records the confirmation run of gates 2 and 4 (section 5), keeps gate 1 advisory (section 6) and says where gates 2 to 4 would sit in the implementation phase of spec 44 (section 7); gates 2 to 4 have no code here. Numbered 44 until 2026-12-15; renumbered because spec 44 is the implementation phase. Sources: [06-detail-design-and-ut.md](06-detail-design-and-ut.md), [19-deliverable-fit.md](19-deliverable-fit.md) (quality report), [44-implementation-phase.md](44-implementation-phase.md) (the TDD loop that writes tests from UT cases). Evidence: the study of group M3, course IT5440 (program analysis), Hanoi University of Science and Technology, 2026, which measured UT specifications produced by this tool on open-source projects (section "Evidence").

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
2. **Passing is not enough.** On the 45 instances where the agent had the UT specification, averaged over two runs, 78.9% of the tests passed on correct code but only 46.7% killed every mutant of the benchmark; that gap is what gates 2 to 4 address. A confirmation run then measured gates 2 and 4 on instances not used before (section 5).

## 1. Gate 1: acceptance targets kept (implemented)

`quality/ut_gate.py`, rule **UTQ-01**, advisory:

- `acceptance_targets(intake)` reads every line that starts with `Then` in an intake, removes quoted values and `<placeholders>`, and keeps the content words (lower case, three letters or more, without a short stop list, crudely stemmed). One word set per step.
- `lint_acceptance_targets(content, targets)` reports each **active UT** case whose expected result and steps share no word with any target set. The message names up to three targets.
- The quality report (`masterba quality`) runs the rule on each `TEST_UT` document, against every intake of the project, and lists UTQ-01 with the style findings. No model is called; nothing is blocked.

Measured on the 415 labelled cases (rule chosen after reading the labels, so this is fit, not validation): UTQ-01 reports 102 of the 107 cases labelled untestable, and 51 cases with other labels in four features. Treat a finding as a question to the reviewer, not as a verdict.

Limits: English Gherkin `Then` steps only. An intake without them (free text, Japanese) gives no target and no finding. Word overlap does not judge meaning: a case can name the target and still test something else.

## 2. Gate 2: wiring (interface)

Input: one generated test file per UT specification and the product code it targets. The gate runs the test in a sandbox on the correct code and applies static rules for traps seen in the study (for example a step binding that never runs, a test that patches the code under test). Rules may be expressed as configuration of an open-source static analyser rather than as code here. Output: pass, fail with log, or a static warning with the rule id. One repair request per warning. Measured in section 5; where it sits in spec 44, section 7.

## 3. Gate 3: assertions against the specification (interface)

The prompt for test generation states that the specification, not the current code, is the oracle, and that a test must not be edited to pass. The gate flags a test whose assertions changed between the first draft and the passing version. Not measured yet.

## 4. Gate 4: fault detection on a mutant sample (interface)

For each target, a fixed sample of mutants (at most 10, chosen by a hash of the target and mutant ids before any test is written) is run against a test that passed gate 2. A surviving mutant is reported with its location and diff; one repair round may add assertions; the same sample is scored again. The primary measure is the kill rate on mutants outside the sample, so that the feedback on the sample does not count as success. Measured in section 5.

## 5. Part 2: the confirmation run of gates 2 and 4

Source: the study's result file for this run; the protocol was committed before any test was generated. A second member recomputed the pass, KC, test and interval figures independently from the per-mutant outcomes; the cost and the gate 4 warnings before repair were not checked a second time. Figures are rounded from that file, not recomputed here.

**Design.** 40 instances of python-docx and algorand-sdk that no earlier run had used, frozen before generation. The tool wrote the UT specifications once per feature; both arms used the same ones. Two arms per instance:

- *control*: the agent writes the test once, from the UT specification;
- *gates*: the same, then gate 2 (static rules, and a sandbox run on correct code) with at most one repair, then gate 4 with at most one repair; gate 2 runs again after each repair. At most three agent sessions per instance.

Gate 4 used, per instance, 10 mutants chosen by a hash of the instance and mutant ids before any test was written. The primary measure, **KC outside the sample**, is the share of instances whose final test passes on correct code and kills every mutant of the instance's pool except those 10. One model and agent version for both arms. No gate 1 in either arm.

The tool did not finish the feature `v2algodclient_responses` within the 20 model calls the protocol allowed per feature, so its two instances were dropped from both arms before scoring: 38 pairs (python-docx 20, algorand-sdk 18) in 13 features.

**What improved.**

| Measure | Control | Gates |
|---|---:|---:|
| Test passes on correct code | 33/38 | 38/38 |
| KC outside the sample (primary) | 15/38 (39.5%) | 24/38 (63.2%) |
| Mean kill rate outside the sample, passing tests | 82.3% (n=33) | 97.1% (n=38) |

- KC outside the sample: +23.7 percentage points; 9 pairs better, 0 worse, 29 equal. Sign-flip test by feature, exact, two-sided: p = 2/128 = 0.016. 95% cluster bootstrap interval: +11.1 to +36.8 points. The rule written before the run (alpha 0.05, positive difference) is met.
- Both projects moved: python-docx 7/20 to 12/20, algorand-sdk 8/18 to 12/18 (descriptive).
- Gate 4 warned on 15/38 tests before its repair and on 2/38 after. The repair was aimed at those warnings, so the drop is expected by design, not separate evidence.

**What did not, and what it cost.**

- Gate 2's static rules warned on 2 of the 6 tests that failed in the sandbox and on none of the 32 that passed: they found 2/6 runtime failures. The sandbox run, not the rules, carried gate 2.
- Model tokens for writing and repairing tests were about 63% higher in the gates arm (9.03 M against 5.54 M observed; one gates session has no token count), and agent session time 60.3 against 34.0 minutes. Running the gates (sandbox and mutant sample) took 6,814 s of machine time.
- The effect belongs to the whole loop (gates, repair and the mutant feedback), not to one gate. The feedback shows the agent part of the code, and the mutants outside the sample sit in the same code.
- Whether a gate 4 warning is a real fault of the test against the scenario (the business contract) was not labelled; its false-alarm rate against the contract is unknown.
- One model, two projects, 13 features, tests written against code that already existed. This is not yet evidence for the TDD loop of spec 44, where the code is written after the tests (section 7).

## 6. Decision: gate 1 stays advisory

Gate 1 does not move into the UT writer loop: UTQ-01 stays a finding of the quality report for the reviewer. Reasons: the rule was chosen after reading the labels (section 1), it flags 51 cases that have other labels, and the confirmation run did not include gate 1, so nothing shows that feeding it back to the writer helps.

## 7. Where gates 2 to 4 would sit in spec 44

Spec 44 writes a test for every UT case of a slice before the code (red), then has the coder make it pass (green). Proposals only; no code in this spec.

- **Gate 2.** Green already runs the slice's tests in the sandbox and sends failures back with the runner output. What the study adds is a short list of static rules for known traps in test files (in the study: assigning to `context.table` or `context.text` in a behave step; a client URL that already holds `/v2`, or the request URL read before the request runs; a default value `false` or `0` passed to a setter without a guard). They could be advisory code gates (spec 44 section 7) on test files. Since they found 2 of 6 runtime failures, they should not block.
- **Gate 3.** The *tests untouched* gate of spec 44 already stops the coder from editing a test after red. The test writer may still change a test when it answers a coder question (spec 44 sections 4.5, 10.4 and 10.8). Gate 3 would show the reviewer every test whose assertions changed after red, with the question that led to the change.
- **Gate 4.** The missing gate. After green and the code gates of a slice: mutate the production files the slice touched, run a fixed sample (at most 10 mutants, chosen by a hash of the slice and mutant ids, never by their outcome) against the slice's tests, send the surviving mutants with their location and diff to the test writer for one round that may add assertions but not remove them, and score the same sample again. Report the kill rate on mutants outside the sample per slice. Open points for the owner: a mutation tool per stack (for example mutmut for Python, StrykerJS for TypeScript), its sandbox time, and the token cost (about +63% for test writing in the study).

## Non-goals

No blocking gate. No change to the UT writer prompt, the QA checklists or the review gates of spec 15. No change to the implementation phase of spec 44: section 7 is a proposal for its owner.

## Acceptance criteria

1. A UT case whose expected result and steps share no content word with any `Then` step of the intake gets UTQ-01; a case that names the target does not; removed cases and IT/ST cases are not checked; an intake without `Then` steps gives no finding.
2. `masterba quality` lists UTQ-01 for a `TEST_UT` document with such a case.
3. `uv run pytest`, `ruff`, `mypy` pass; `docs/architecture/11-code-map.md` describes the rule.
4. Part 2 (after the confirmation run): this spec records the measured effect of gates 2 and 4 with its source, and states whether gate 1 moves into the UT writer loop. Done in v0.2: sections 5 and 6.
