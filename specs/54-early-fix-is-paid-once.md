# Spec 54: an early fix that changes nothing is not paid for again

Status: v0.1 (2026-12-31). From the review of the harness after the car booking run (RUN-0005 on a copy, 2026-12-25 and 26). Extends spec 47 sections 5 and 6.15. Direction of the owner: true root cause first, a small targeted change, nothing that works today may regress.

## 1. What was found

Four pull requests of the car booking run (150, 151, 152, 161) each repaired one case in which the harness paid agents to fix a failure they could not fix: a setting the step did not set (spec 47 section 6.15), an ST case that needs the data of a later slice (section 5.6), a finding of the reviewer that only a later slice can satisfy (section 5.6), a case on data from before a change (section 6.22). Together they cost about 1.5 to 2 million tokens before they were repaired.

The code was read again for what these cases have in common, without a model call:

| Where fixes are paid | What ends them today |
|---|---|
| The system step (`team/impl_system.py`) | Two fixes in a row without more passing cases end the step (spec 47 section 6.3) |
| The slice loop (`team/impl_loop._green`) | The attempts of the coder; the code gates end it when their count of problems does not fall; a repeated failure goes to the test writer (spec 44 10.46) |
| The early IT and ST cases of a slice and the smoke case (`team/impl_early._prove`) | Only the number of turns (`IT_FIXES` 2, `ST_FIXES` 2, `SMOKE_FIXES` 3); since spec 47 section 6.15 also a setting without a value that is named twice |

**Cause.** The early step is the only place where a turn of the coder that leaves the same failures, with the same cause, is followed by another paid turn. Sections 5.6 and 6.15 describe turns paid on a failure that the turn could not change. Section 6.15 repaired this for one kind of failure; any other failure that no agent of the slice can repair still costs every turn.

The early cases are an early net (spec 47 section 5): a case that still fails is left to the system step, which runs it again with its own stop on no gain. Ending the early fixes sooner therefore loses no case.

## 2. The rule

- In the early IT and ST step of a slice, the failing cases are compared before and after each turn of the coder: their ids, and the cause of each (`impl/causes.signature`: level, step and the message without ids, numbers, dates and quoted values).
- When a turn of the coder leaves the same cases failing for the same causes, the fixes end: the cases are left to the system step, as when the turns are used up, and the log says `early-no-gain`.
- A turn that changes the set of failing cases or one of their causes counts as progress, and the next turn is paid as before. So is a correction of the e2e writer.
- **The smoke case keeps its turns.** When it still fails, the run stops (spec 47 section 5.3): a stop costs a resume, which is dearer than a turn. Only section 6.15 ends its fixes early, as today.
- Nothing else changes: the number of turns, the questions of the coder, the e2e writer's turn before the coder, the system step and the strong tier.

## 3. What is not changed, and why

- **The strong tier.** After two failed attempts a role moves to the strong tier (spec 44 section 5). With this rule an early fix that changes nothing ends before that point; in the slice loop and the system step a failing attempt is still a reason to try a stronger model.
- **The slice loop.** A unit test that fails the same way twice is already sent to the test writer (spec 44 10.46), and the attempts are few.
- **A classifier of failures.** Reading a failure to decide whether an agent can fix it is what the rules of sections 5.6, 6.15 and 6.22 do for their cases. A general classifier would be a guess; comparing what a fix changed is not.

## 4. Tests

- `tests/pipeline/test_impl_early.py`: an IT case that fails the same way after one turn of the coder is left to the system step after that turn; a turn that changes the message gets the next turn; the smoke case keeps its turns.
