# Spec 71: the document stages read the part of their prompts that stays the same from the cache

Status: v0.1 (2027-01-02). First item of the owner's list of 2027-01-02 after the review of retrieval in the flow (the review ranked it first: no model run is needed to build it, and it saves on every round of every document stage). Builds on spec 47 section 6.4 (`STABLE_END` and the cache marks of `AnthropicLLM`) and spec 56 (tokens by kind: new input, input read from the cache, output). Numbers 59 to 62 stay with the template plan of spec 58 and 64 to 66 with the plan after the architecture review, so this spec is 71. Direction of the owner: true root cause first, a small targeted change, nothing that works today may regress.

## 1. What was found

The four document stages (BRD, SRS, 基本設計, 詳細設計) run their writers and the QA reviewer in rounds: a draft, a review, a revision, a review again. Every round sends the same system prompt and, for a writer, the same upstream (the intake, the BRD, the SRS or the Basic Design), the same sections of the document above and the same Reference_Block (spec 12) again. Only the previous draft and the feedback change. For the reviewer the upstream, the checklist and the block stay the same and only the draft changes.

**Cause.** `AnthropicLLM` marks the system prompt and the part of the user prompt before `STABLE_END` for the prompt cache, and marks nothing when the user prompt has no `STABLE_END` (spec 47 section 6.4). Only the briefs of the implementation phase carry the line. The writers, testers and the reviewer of the document stages never send it, so each of their calls pays the whole prompt as new input, the system prompt included.

## 2. What is marked

The user prompt of each call puts what stays the same over the rounds of the stage first and ends it with `STABLE_END`; what may change comes after the line. `llm.base.mark_stable(stable, rest)` writes `stable`, a blank line, the line and, when there is a rest, a blank line and the rest, so the part before the line is the same text in a first draft (no rest) and in the revisions after it.

| Call | Before the line | After the line |
| --- | --- | --- |
| BRD writer | the numbered intake, the block | the previous draft and the feedback |
| SRS writer | the BRD, the BRD's sections, the block | the previous draft and the feedback |
| Basic Design designer | the SRS, the BRD, the SRS's sections, the block | the previous design and the feedback |
| Detail Design designer | the Basic Design, the SRS, the Basic Design's sections, the block | the previous design and the feedback |
| designer's supplement request (items not yet realised or refined) | nothing (the system prompt is marked) | the request |
| IT/ST tester | the SRS | the design, the block, the previous tests and the feedback |
| UT tester | the Basic Design | the detail design, the block, the previous tests and the feedback |
| reviewer of a writer or a designer | the upstream, the block | the draft and the errors of an unusable report |
| reviewer of the tests | the SRS or the Basic Design | the design the tests are read against, the block, the draft and the errors |

- The block of a writer and of a designer is looked up with the upstream, which does not change within the stage, so it is stable. The block of a tester is looked up with the design, which a round may change, so it stays after the line.
- `qa_reviewer.review` takes `changing_upstream`, the part of the upstream that may change between rounds; the pipelines of the design stages pass the design there when they review the tests. The block of the reviewer now comes before the draft (it came after it); without a block the request is as before.
- The system prompt of a writer, a tester or the reviewer is the same for every call of it within a stage (its agent prompt, the output language, the reviewer's checklist, the approved lessons of spec 69), so marking any line caches it too.

## 3. What the client sends

`AnthropicLLM` works as spec 47 section 6.4 says, with one change: a prompt that ends with the line sends the part before it as its only content block, marked, where it sent a second block `(nothing more)` before. The block is the same text as the first block of the revisions that follow, so a revision reads it from the cache. A prompt that is only the line still sends `(nothing more)`.

Other clients (Claude Code, the fake and the replay clients of the tests and of spec 53) send the line as text, as they do for the implementation briefs; it is an HTML comment and asks nothing. A replay matches calls by tool, not by text, so runs recorded before this spec still replay. `MASTERBA_PROMPT_CACHE=off` still sends no marks and the line as text.

## 4. What it costs and saves

A read from the cache is priced at about a tenth of new input and a write at about 1.25 times (five minutes). A stage that passes in its first round pays the write once on the stable part with no read after it; every further writer round, supplement request or review round with the same stable part reads it. A cache holds for five minutes after its last read; a call that comes later, for example after a long design round with the tester, writes it again. A part shorter than the model's smallest cacheable prompt is not cached and costs nothing more.

The saving shows in the figures that exist: `LLMResult.cached_tokens`, the benchmark's tally of cached input per model (spec 17, spec 56) and the usage ledger. It has not been measured with a real model: the paid benchmark runs wait for the owner.

## 5. Tests

- `tests/agents/test_stable_prompts.py`: each writer sends the same part before the line in its first draft and its revision, with the block in it; the testers keep the design after the line; the supplement requests start with the line; the reviewer puts the upstream and the block before the line, and with `changing_upstream` only the upstream.
- `tests/llm/test_prompt_cache.py`: a prompt that ends with the line sends one marked block, the same as the first block of a prompt with a rest.
- `tests/agents/test_prompt_identity_property.py` (Property 20, an empty knowledge base leaves prompts unchanged): the prompts without the line are the frozen ones of `tests/prompt_oracle.py`, and each has the line once.

## 6. Limits

- Only the document stages' writers, testers and reviewer of the pipelines. The revision of a stored document by a DR (`change/`) and the agents of the quality and readiness readers are not changed.
- A revision in patch mode (spec 43) asks with another tool than a full draft, so it reads the cache only from other patch revisions.
