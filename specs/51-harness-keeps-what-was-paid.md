# Spec 51 — The harness keeps what was paid for and says what it knows

Status: v0.1 (2026-12-25). From the owner's request to review prompts, tools and harness before a new medium project is run. Extends specs 04, 05, 11, 33, 39, 40, 42, 44, 47 and 49. Every rule holds for all projects.

## 1. What was found

Checked at `e884bfb`. "Reproduced" means with a fake model, without a paid call.

| # | Finding | Cause | Evidence |
|---|---|---|---|
| 1 | An answer cut at the output limit, or one without its result field, counts as "no issue" | the result lists default to empty, and a cut is only noticed when the model had not called the tool yet | reproduced: QA, code review, contradiction check |
| 2 | One 500 or 502 ends a document stage; when it hits the tester, the design draft that was paid for is lost and the run cannot resume | only 429, 503 and 529 are waited for; the checkpoint is written once design and tests both passed their gates | reproduced |
| 3 | A writer is told what is wrong and not what to change; a coder is told only that its answer "could not be read" | `format_issue` drops `action_required`; the implementation loop drops the reason of an unusable answer | reproduced / read |
| 4 | QA judges a Detail Design against the SRS and a Basic Design against the BRD (DD-08, BD-08) without being given them | the writers get them since spec 33 section 4, the reviewers do not | read |
| 5 | A first unusable QA answer and the contradiction check of spec 49 are missing from the token count | the tokens are dropped where the error is caught | reproduced / read |
| 6 | The prompt of the e2e writer says that only the administrator exists and creates every other user | written before the accounts per role of spec 44 section 10.44 | read |

## 2. An answer counts only when it is whole

- An answer that stopped at `max_tokens` is never used, also when the model had begun the tool call. It is asked for once more with more room, as in spec 45 section 6; cut again, it is an `LLMOutputError`.
- The field that carries a verdict is required: `issues` of a QA report and of a code review, `conflicts` of the contradiction check, `gaps` of the readiness review. An empty list still means "nothing found"; a missing list is an unusable answer. Other lists keep their default: leaving them out is no verdict.

This also covers `claude-code:` models, whose answers go through the same models. Whether that CLI reports a cut answer was not checked.

## 3. A failing endpoint costs a wait, not the run

- `AnthropicLLM` also waits and retries on other server errors (500, 502, 504) and on a lost connection, with the waits and the limit of spec 40. A timeout is not repeated further: spec 44 section 10.49 already bounds it.
- `ClaudeCodeLLM` does the same when the CLI reports an API error of the 5xx kind, an overload or a lost connection. A used-up quota or a rate limit is not waited for: it lasts hours.
- The design loop writes its checkpoint as soon as the design has passed its gate, with the tests as they stand (none, or the last ones that passed). `--resume` then goes on with the tester.
- No other model takes over by itself: that could lower the quality without anyone noticing.

## 4. Feedback in full

- `format_issue` adds `Fix: <action_required>`, as the implementation phase does.
- The architect, the slice splitter, the design reader, the test writer, the coder, the e2e writer and the code reviewer get the reason their last answer could not be used, scrubbed and cut like in the document phase.
- The design reviewer gets the SRS for a Detail Design and the BRD for a Basic Design, in the same tags as the writer. The reviewer of the tests does not: its checks do not name them. DD-03 names the SRS as a base too, as the writer's rule 3 does.

The cost is one more document in each design review.

## 5. Counted tokens and prompts that agree with the code

- The tokens of an unusable QA answer and of the contradiction check are charged to their run. No call is added; the total only becomes honest.
- Rule 3 of `impl-e2e-writer`: the accounts the brief names are used first; only a user the design has the administrator create is created that way. The front matter of both test writers names the standard tier.

## 6. Not in this spec

References of a question to a draft item (next change), what the design prompts ask for (its cause is to be confirmed first), caching, one shared fix loop, file tools for the coder.

## 7. Validation

Tests with fake models for each rule: a cut tool call is asked again and never accepted; a missing `issues` is unusable and an empty one passes; 502 and a lost connection wait and succeed, a quota message and a 400 do not wait; a tester that fails after a good design leaves a checkpoint from which the run finishes without a second design call; the fix, the reason and the upstream text reach the prompt; the counts include the lost answers. No existing test is weakened.
