# Spec 48 — UT quality gates

Status: v0.3 (2026-12-22). Part 1 (gate 1) implemented. Part 2 records the confirmation run of gates 2 and 4 (section 5), keeps gate 1 advisory (section 6) and leaves gates 2 to 4 in the backlog (section 7); they have no code here. v0.3 follows the review of 2026-12-20: gate 1 compares a case only with the scenarios it traces to, skips documents that are not in English, and matches words and steps better (section 1). Numbered 44, then 45, then 47, before those numbers were taken by other specs. Sources: [06-detail-design-and-ut.md](06-detail-design-and-ut.md), [19-deliverable-fit.md](19-deliverable-fit.md) (quality report), [44-implementation-phase.md](44-implementation-phase.md) (the TDD loop that writes tests from UT cases). Evidence: the study of group M3, course IT5440 (program analysis), Hanoi University of Science and Technology, 2026, which measured UT specifications produced by this tool on open-source projects (section "Evidence").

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

- `acceptance_targets(intake, cited)` reads the `Then` steps of an intake, and each `And` or `But` that continues one; a step may be a list item (`- Then`, `* Then`, `1. Then`). It removes quoted values and `<placeholders>` and keeps the content words: lower case, three letters or more, without a short stop list, and stemmed so that *submit*, *submits* and *submitted* are one word while *status* keeps its ending. One word set per step.
- `traced_targets(store, content)` gives each case its own targets: it walks the trace links up from the case to its active requirements and reads the intake lines they cite (`intake/<file>#L<a>-L<b>`). A requirement often cites the `When` line only (section "Evidence", 1), so the citation is widened to the scenarios it touches. In an intake without scenarios, or with a citation outside them, every `Then` step of that file counts. Other intakes never count.
- `lint_acceptance_targets(content, targets_by_case)` reports each **active UT** case whose expected result and steps share no word with any of its targets. The message names up to three targets. A case that traces to no intake is not reported: the missing link shows in the "Upstream traced" figure of the report.
- The quality report (`masterba quality`) runs the rule on each `TEST_UT` document when the project's `document_language` is `en`, and lists UTQ-01 with the style findings. No model is called; nothing is blocked.

Measured on the 415 labelled cases. The rule was chosen, and in v0.3 changed, after reading the labels, so this is fit, not validation.

| Rule | Untestable cases reported | Cases with other labels reported |
|---|---:|---:|
| v0.2 (commit `eeb6b36`) | 102 of 107 | 51 |
| v0.3 | 102 of 107 | 31 |
| v0.3 without the trace (every step of the intake) | 102 of 107 | 25 |

The drop comes mainly from reading the `And` steps. The trace costs 6 more reports on this data, where each project has one intake; it is kept because without it a step of an unrelated scenario or intake can hide a real loss. Treat a finding as a question to the reviewer, not as a verdict.

Limits:

- **English documents and English Gherkin steps only.** The rule compares words, so it cannot compare a Japanese specification (the default `document_language`) with an English intake: every case would be reported. It is skipped for documents in another language. An intake without English `Then` steps (free text, Japanese) gives no target and no finding. In both situations the report has no UTQ-01 line, which does not mean that the cases were checked.
- Word overlap does not judge meaning: a case can name the target and still test something else.
- The stemming covers regular endings only: *sent* and *send* stay two words.

## 2. Gate 2: wiring (interface)

Input: one generated test file per UT specification and the product code it targets. The gate runs the test in a sandbox on the correct code and applies static rules for traps seen in the study (for example a step binding that never runs, a test that patches the code under test). Rules may be expressed as configuration of an open-source static analyser rather than as code here. Output: pass, fail with log, or a static warning with the rule id. One repair request per warning. Measured in section 5; backlog in section 7.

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
- One model, two projects, 13 features, tests written against code that already existed. This is not yet evidence for the TDD loop of spec 44, where the code is written after the tests.

## 6. Decision: gate 1 stays advisory

Gate 1 does not move into the UT writer loop: UTQ-01 stays a finding of the quality report for the reviewer. Reasons: the rule was chosen after reading the labels (section 1), it flags 31 cases that have other labels (51 before v0.3), and the confirmation run did not include gate 1, so nothing shows that feeding it back to the writer helps.

## 7. Backlog: gates 2 to 4 in the implementation phase

Not planned here, and no code in this spec. Notes for whoever takes it up, checked against the code on 2026-12-22:

- **Gate 2** would be an advisory check in `impl/code_gates.py` on the test files of a slice. The loop already runs those tests in the sandbox, so only the static rules for known traps are new, and they found just 2 of 6 runtime failures in the study.
- **Gate 3** has its base in `check_tests_untouched`: the coder cannot change a test after red. What is missing is to show the reviewer each test the test writer itself changed after red while answering the coder (`_answer` in `team/impl_loop.py`).
- **Gate 4** has no counterpart. It would run in `team/impl_loop.py` after the code gates of a slice pass, and it needs a mutation tool per stack, sandbox time, and about 63% more tokens for test writing (section 5).

## Non-goals

No blocking gate. No change to the UT writer prompt, the QA checklists or the review gates of spec 15. No change to the implementation phase of spec 44: section 7 is a backlog note. No check of Japanese documents: that needs a comparison across languages and a spec of its own.

## Acceptance criteria

1. A UT case whose expected result and steps share no content word with any acceptance step of the scenarios it traces to gets UTQ-01; a case that names the target does not; removed cases and IT/ST cases are not checked; an intake without `Then` steps gives no finding.
2. `masterba quality` lists UTQ-01 for a `TEST_UT` document with such a case; adding an unrelated intake does not change the finding; a Japanese document gets no UTQ-01.
3. `uv run pytest`, `ruff`, `mypy` pass; `docs/architecture/11-code-map.md` describes the rule.
4. Part 2 (after the confirmation run): this spec records the measured effect of gates 2 and 4 with its source, and states whether gate 1 moves into the UT writer loop. Done in v0.2: sections 5 and 6.
