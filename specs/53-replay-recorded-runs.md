# Spec 53: a change of the harness is tried on a recorded run before a paid one

Status: v0.1 (2026-12-31). From the review of the harness after the car booking run (`社用車予約管理`, RUN-0005 on a copy, 2026-12-25 and 26). Extends spec 47 section 7. Direction of the owner: true root cause first, a small targeted change, nothing that works today may regress.

## 1. What was found

The car booking run reached `done` (UT 204, IT 51, ST 33) and used 12.55 million tokens in its implementation stage, against a first cap of 5.5 million. Thirteen pull requests changed the harness while it ran (PR 149 to 161). Each was tested with `FakeLLM` and recorded sandbox results, and each said "not run with real models yet". The next paid resume was the first real test of every one of them, and several resumes showed the next fault of the harness instead of progress.

| Finding of the run | Tokens, as reported | PR |
|---|---|---|
| SL-07: a screen file was left out of the coder's brief when the attached files were full, but recorded as shown | about 800,000 | 149 |
| The sandbox lacked a setting the design asks for; three rounds of fixes nobody could make | 456,000 to 680,000 | 150 |
| SL-10: an ST case ran before the slice that creates its data | 521,000 | 151 |
| SL-14: about 100,000 characters of files sent again for each small test fix; the questions of the slice used up | about 800,000 over a usual slice | 153, 154 |
| SL-15: the e2e writer was not shown the screens and guessed a date format twice | about 600,000 over a usual slice | 155 |
| A resume asked for four ST cases that were written already | 61,000 | 158 |

Most of these are faults in what a brief carries or in the order of the calls. Such a fault does not need a model to be seen: the operator of the run found the fault of PR 149 by sending the recorded requests of SL-07 through the changed code ("the files attached to an error went from 22 to 2"), by hand and once.

**Cause.** Spec 47 section 7.1 keeps the results of the sandbox, so a gate can be tried again on them. The answers of the models are kept too, in the transcripts of the run, but nothing gives them back to the harness. A change of the briefs, of the order of the calls or of a stop can therefore only be seen in a paid run.

## 2. The rule

`masterba run impl --resume RUN-#### --replay DIR` resumes a run on a copy of the project and answers every model call with the answer recorded in the transcripts in `DIR`, in their order. No model is called and no token is spent. The sandbox runs as in a paid run.

- **What it needs.** A copy of the project as it was before a paid resume (the backups taken before each resume), and the transcripts of a later copy of the same run (`runs/RUN-####/transcripts`). The calls recorded after the transcripts the resumed copy already holds are the ones answered; the earlier ones belong to what the copy has done already.
- **A call.** The harness asks with a tool name. The next recorded call answers when it was made with the same tool name: its recorded answer is given back; a recorded answer that could not be read (`<role>-unusable`) is raised as unreadable; a call that got no answer is raised as no answer. The probe of the preflight (spec 47 section 3) is answered without using a record.
- **The first difference ends the replay.** When the harness asks with another tool than the next record, or when the records are used up, the run stops the way Ctrl-C stops it: green slices are kept, the stop names the call. Every later call stops as well, also one that a broad handler of the harness would catch.
- **What it reports.** `runs/RUN-####/replay.json` and the JSON line the command prints carry: the calls answered, how the replay ended (`finished`, `diverged`, records left over), the first difference (number of the call, the tool asked, the recorded tool and its file), and for each answered call its recorded file, tool, the characters of the recorded request and of the request now, and the files shown in full (`<file path=...>`) or as a surface (`<surface path=...>`) that the request now drops or adds. The sums of both sizes are given.
- **What it is for.** Before a paid resume with a changed harness, the replay shows on the real data of the run whether the briefs became smaller, whether a file an error names is in them, and where the run now goes another way than it went. A change that is meant to save calls shows that as an earlier difference. A difference that was not meant is found at no cost.
- **What it does not do.** It says nothing about what a model would answer to a changed brief. That stays the paid run's question.

The command refuses `--replay` without `--resume`, and a `DIR` that is the resumed run's own transcripts folder, which the replay writes to.

## 3. Limits

- The transcripts are written with secrets and personal data redacted (spec 30). An answer that held such a value is given back as recorded; a replay of it can differ from the paid run.
- The sandbox runs again. A test that depends on the time of day or on the machine may pass or fail otherwise than in the record, and the run then asks for another call: that is shown as the first difference.
- The size of a request is compared in characters; the record holds no tokens per request.

## 4. Tests

- `tests/llm/test_replay.py`: reading a transcript folder (order, the part already done, answers, unreadable answers, calls with no answer), a matching call, a different tool, records used up, the probe, the report of dropped and added files.
- `tests/pipeline/test_impl_replay.py`: a fake run is recorded; the same run replayed on a fresh copy answers every call from the record, calls no model and ends `finished` with equal request sizes; a replay that runs out of records stops like Ctrl-C and keeps its green slices.
- The command refuses `--replay` without `--resume`.
