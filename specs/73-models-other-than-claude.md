# Spec 73: the document stages run with models other than Claude

Status: v0.1 (2027-01-02). From the owner's smoke run of 2027-01-02: the spec 17 benchmark, case `expense-en`, one run per model, six models other than Claude through an Anthropic-compatible gateway (`ANTHROPIC_BASE_URL`). No model reached `done`, and every run stopped on the harness, not on the quality of its documents. Builds on spec 17 (the benchmark and its token tally), spec 36 (salvage of a design draft), spec 45 section 6 (one retry with more room when an answer is cut), spec 51 (no cut or empty answer counts as a pass) and spec 56 (tokens by kind). Number 66 stays with the automatic model choice, so this spec is 73. Direction of the owner: fix the harness first, then measure again; keep each change configurable.

## 1. What was found

| Model | Stopped at | Why |
|---|---|---|
| qwen3-coder-next | BRD, 3 rounds | the tool input held its list as something other than a list, three times |
| gpt-5.6-luna | BRD | `evidence_quote is not found` for requirements 8, 18 and 19 |
| minimax-m2.1 | SRS, 3 rounds | QA objections on one item (a quality result, not a harness one) |
| minimax-m2.5 | Basic Design | output cut at 64,000 tokens, then "not a list" |
| kimi-k3 | Basic Design, 3 rounds | `data_fields` missing on items 21 to 43 of one answer |
| gpt-5.6-sol | Basic Design | the stage budget: 275,617 used, the next call priced at ~40,115, over 300,000 |

And the gateway reported 0 output tokens, or nearly 0, for every answer, so the runs' budgets, the usage ledger and the benchmark's cost read far too low.

An unusable answer costs a whole round (`team/loop.unusable_answer`, `design_test_loop._designer`): the writer gets the validation error as feedback and writes again from the start; three such answers end the run.

## 2. Answers in the wrong form (`llm/structured.py`, `AnthropicLLM.generate`)

**Repair.** Before the answer is validated, `repair_input(payload, schema)` walks it with the tool's schema and undoes these slips, and only these:

- a JSON text where an array or an object is asked for is read as its value (a code fence, words before the first bracket or after the last, and commas before a closing bracket are tolerated);
- one object where a list is asked for becomes a list of one;
- `null` for a field that is not required and does not take `null` is left out, so the field gets its default;
- an input wrapped in one more object (`{"BrdDraft": {...}}`, `{"input": "{...}"}`) is unwrapped, when the inner object has the schema's required fields;
- an answer that made no tool call but wrote the JSON object in its text is read from the text.

Repair never invents a value: an answer that lacks content still fails its validation. The repairs made are logged (`answer of TOOL repaired: ...`).

**One re-ask.** An answer that still does not fit, or that did not call the tool, is asked for once more in the same request before it counts as unusable: the first request as it was (so a prompt cache still reads it), the answer as the assistant's turn, and a failed `tool_result` that lists where the input did not fit (at most 15 places, `input.requirements: Input should be a valid list`). Both answers are charged. Only when the second answer is unusable too does the call raise `LLMOutputError` and the round is lost as before.

Settings: `MASTERBA_OUTPUT_REPAIR=off` validates the answer as it came; `MASTERBA_SCHEMA_RETRIES` (default 1, 0 turns the re-ask off).

## 3. Answers cut at the output limit (`agents/salvage.first_draft`)

`LLMOutputError` now says whether the answer was cut (`cut`). The client still asks once more with twice the room, up to 64,000 tokens (spec 45 section 6); an answer cut at that ceiling used to end the round.

The first draft of a Basic Design and of a Detail Design is now written in parts when its one answer is cut: the upstream items (SRS items, Basic Design items) are split in two halves; the first half gets the full request (with the BRD or SRS context, the sections and the diagrams), each later half the request of `supplement` (spec 36 section 3: only the items that realise, or refine, these upstream items, beside the names written so far). A part that is cut again is split in two, down to one upstream item; a single item that is cut, or a first part that fails, raises with every token spent; a later part that fails leaves the draft as it is, and the coverage gate names what is missing. The parts are merged by their items, as `supplement` does.

`ProjectConfig.draft_part_size` (default `None`) writes the first draft in parts of that many upstream items from the start, for a model that is known to stop short on long lists (kimi-k3 left `data_fields` out from item 21 on) or to be cut. Revisions are unchanged: a patch (spec 38) is small.

## 4. The budget of a stage (`ProjectConfig.team_token_budget_by_stage`)

A stage may have its own budget: `team_token_budget_by_stage: {"BASIC_DESIGN": 600000}`; a stage not named keeps `team_token_budget` (`ProjectConfig.token_budget_for`). It is used where a stage's team opens, on a resume and in propagation. The Basic and Detail Design stages carry three roles (designer, tester, QA) over their rounds, so the benchmark cases `expense-en`, `hrm-employee-ja` and `timesheet-ja` now give these two stages twice the budget of the others. How a call is priced before it is made (`Stall.would_exceed`) is unchanged.

## 5. Evidence quotes matched loosely (`agents/requirements_analyst.quote_found`)

The BRD gate requires each requirement's `evidence_quote` to be words of its cited lines. With `ProjectConfig.evidence_match = "normalised"` (the default; `"exact"` is the rule before this spec) a quote is also accepted when it differs from the intake only by:

- the width of a character and compatibility forms (NFKC);
- typographic quotes, Japanese brackets (「」『』) and dashes;
- spaces, also spaces between Japanese characters;
- marks around the quote or at its end (quotes, full stops, commas, bullets);
- a line number copied from the numbered intake (`  12| `);
- a cut in the middle written as `...` or `…`, when each fragment is in the cited lines in order and weighs at least 12 (an ASCII character 1, another character 2).

Case, words and word order must still be the intake's, so a quote in the model's own words is refused as before. When a refused quote stands elsewhere in the intake, the gate says where: `evidence_quote is not found in lines 4-4 (it is in lines 5-5: cite those lines)`.

## 6. Token counts the gateway did not report (`llm/usage.py`)

After each request the client estimates the tokens of the prompt and of the answer (4 ASCII characters or 1.5 other characters a token; a cut answer used all its room). A reported count below a quarter of its estimate is not believed: the estimate is charged instead and the result is marked `estimated` (`LLMResult.estimated`, `LLMOutputError.estimated`). The estimate is low on purpose, so Claude's own counts are never replaced. The benchmark's tally counts such calls in a new kind, `estimated`, and the batch report shows it in the column Estimated, so a run whose cost rests on estimates says so. `MASTERBA_TOKEN_ESTIMATE=off` keeps the reported counts.

## 7. Not in this spec

- The QA objections of minimax-m2.1 (SRS) are a result of the benchmark, not of the harness.
- The test writers' first drafts are not written in parts; no model was cut there.
- The `.env` of the smoke run names models the gateway no longer offers; that is the owner's file.

## 8. Tests

`tests/llm/test_non_claude_answers.py` (repair, the re-ask and its request, no call, repair off, a cut marked cut, estimated counts), `tests/agents/test_non_claude_drafts.py` (loose quotes, a design cut and written in halves, parts from the start, a part split again, a single item cut), `tests/models/test_entities.py` (the stage budget), `tests/bench/test_bench_tally.py` (the estimated kind). No model was called.
