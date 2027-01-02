# Spec 72: the coder sends edits, and a role moves to the strong tier only when its failure changed

Status: v0.1 (2027-01-02). Item 4 of the owner's list of 2027-01-02 ("cut the tokens of 製造"), from items 2 and 4 of the second harness review (2027-01-01). Builds on spec 44 (section 5 the model tiers, section 4 the slice loop, 10.26 the shrunk rewrite check, 10.41 the secrets of a written file), spec 47 (section 6.1 cause signatures, 6.4 the files shown in full) and spec 53 (replay of a recorded run). Numbers 59 to 62 stay with the template plan and 66 with the automatic model choice, so this spec is 72. Direction of the owner: true root cause first, a small targeted change, nothing that works today may regress.

## 1. What was found

**Whole files.** `FileChanges` (`impl/agents.py`) holds only `files: [{path, content}]`: every file the coder returns replaces the whole file. A fix of one line in a file of 300 lines is paid as 300 lines of output, and output tokens cost about five times input tokens. The fix attempts of the coder, in the slices and in the system step, are where a run writes most of its output.

**Upgrade by count.** `impl/tiers.UPGRADE_AFTER = 2`: the coder moves to the strong tier at its third attempt on a slice, and in the system step from its third fix, whatever the two attempts before failed on. When both failed the same way (same build error, same failing cases for the same cause), the failure is most often in the test, the design or the stack, not in the model's skill: the strong model pays more for the same result, and the rules that stop a stalled slice (spec 44 10.46 the dispute of repeated failures, the gate stall, spec 47 section 6 no gain) are what settles it.

## 2. Edits

With `ProjectConfig.impl_code_edits` (section 4), the coder's tool answer (`CodeEdits`, a `CodeChanges` with one more list) may hold `edits: [{path, old, new}]` beside `files`, and its system prompt ends with the section `## Edits instead of whole files` (`impl/agents.EDITS_RULE`): an edit replaces `old`, copied exactly from the file as shown, with `new`; a new file, or a file changed in most of its lines, goes whole in `files`; a path is never in both.

Code turns the edits into whole files (`impl/edits.resolve_edits`) right after the answer, before anything else reads it, so the file-request rule of spec 47 section 6.4 (an existing file rewritten without having been shown in full is not applied), the workspace rules, the shrink check of 10.26, the gates and the review see a whole file as before:

- the edits of a path are applied in order, each to the text the edits before it left;
- `old` must occur **exactly once**; the text is compared with the file as the model saw it: its secrets masked as the brief masked them (`Masker.mask_secrets`), and the written file gets them back where they already were (10.41);
- a path that does not exist, is outside the workspace or is also in `files` is refused.

An answer with an edit that does not apply writes **nothing**. The coder is told, as the problem of the attempt: `edit N of PATH: its old text is not in the file` (or `occurs K times in the file`) `; nothing of this answer was written; send PATH whole in files`. The path in the message brings the file in full into the next brief (`error_files`). This is the fall back to the whole file: the next answer sends it whole.

The system step's coder uses the same tool and the same rules. The test writer, the end-to-end writer and the answers to questions still send whole files.

The run's log (`team.log`) has `coder-edits` (how many files an answer changed by edits) and `coder-edits-refused` (the problems).

## 3. The strong tier only when the failure changed

`impl/tiers.upgrade_due(attempt, failures, on_change, upgraded)`:

- without `on_change`: the strong tier from attempt `UPGRADE_AFTER + 1`, as before;
- with it: a role that moved stays; from attempt `UPGRADE_AFTER + 1` it moves only when the failure of its last attempt differs from the failure of the attempt before (fewer than two known failures: it moves, as before). Otherwise it stays on its tier, the log has `coder-stays`, and the stall rules decide.

What an attempt failed on (compared by equality, values replaced as in spec 47 section 6.1, `impl/causes.normalised`):

- **slice loop** (`team/impl_loop._green`): an unusable answer; the answer's problems (refused edits, rewrites of unseen files, workspace rules); the required cases missing; the code gate problems; or the failed step with the cause signatures of its failing cases, or, when no case ran (a build, a type check, lint), its output (`failed_key`);
- **system step** (`team/impl_system._fix`, `_failure_key`): what the coder is asked to fix: the build error while the code does not compile, the failing cases with the causes of their messages, or the review's findings.

Only the coder follows this rule; the test writer and the end-to-end writer keep the count. The review, the architect and the other strong roles are not changed.

## 4. Settings

`ProjectConfig.impl_code_edits` (default true) and `ProjectConfig.impl_upgrade_on_change` (default true). `false` for both gives the briefs, the tool and the model choice of before this spec, so a run recorded before it replays (spec 53) as before; replay answers every model call from the record whatever its model, and a recorded answer of whole files is a valid answer with edits on, so a replay with the defaults goes through and reports the longer system prompt of the coder.

`ImplContext.code_edits` and `upgrade_on_change` are false unless the run's config sets them (`pipeline/impl.run_impl`), so the loops used directly in tests keep the old behaviour.

## 5. Limits

- The saving is not measured here. The measure is the coder's output tokens per attempt and the strong tier's share (spec 56 `token_split`, the report's calls by model) of a run of the reference project with both settings off and on; it costs model calls and is made only on the owner's word.
- A model may copy `old` wrongly more often than it rewrites a file wrongly; each refused edit costs one attempt, with the file in full in the next brief.
- Two different failures with one root cause (a build error that moves from file to file) count as a change and still move the coder up.
- A resumed system step starts its list of failures again; the role stays up if it had moved (`SystemStats.upgraded`).

## 6. Tests

- `tests/impl/test_edits.py`: edits in order become the whole file; files and edits together; an `old` not found or found twice, a missing file, a path outside the workspace and a path in both lists refuse the answer; the message asks for the whole file; an answer without edits is left as it is; a masked secret in `old` matches and is kept; the coder's prompt and tool change only when edits are on.
- `tests/impl/test_tiers.py`: `upgrade_due` with and without `on_change`.
- `tests/pipeline/test_impl_edits.py` (with `FakeLLM` and `FakeSandbox`): a slice fixed by an edit writes the edited file; a refused edit writes nothing and the next brief asks for the whole file; `impl_code_edits` false asks as before; the same type error twice keeps the coder on its tier; a changed error moves it up; the failure keys of the system step.
- The tests of specs 44 to 71 that count attempts on the strong tier run with `impl_upgrade_on_change` false (fixture `count_upgrades`).

## 7. Acceptance

- [x] Sections 2 to 4 built, with the tests of section 6.
- [x] The full suite, ruff, ruff format and mypy strict pass as on main; coverage stays above the floor (2381 passed, 97.06 %).
- [ ] A run of the reference project with both settings off and on (on the owner's word; it costs model calls).
