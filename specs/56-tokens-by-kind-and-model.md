# Spec 56: a run says what its tokens were: new input, read from the cache, output, per model

Status: v0.1 (2027-01-01). From the review of the harness after the car booking run (`社用車予約管理`, RUN-0005 on a copy, 2026-12-25 and 26), item 5. Extends spec 47 section 3 and spec 24 section 4. Direction of the owner: true root cause first, a small targeted change, nothing that works today may regress.

## 1. What was found

The clients count three kinds of input as one number: new input, input written to the prompt cache and input read from it (`llm/anthropic_client.py`, `llm/claude_code.py`). The budget counts all of it, which is right for a cap on the weekly usage. The ledger of a run keeps the part read from the cache (`tokens_cached`, spec 47 section 3), but what the run reports to its operator is one total per model and per role. The car booking run reported 12.55 million tokens for its build; how much of that was read from the cache, and how much went to the strong tier, could not be told from the report or the printed summary.

A token read from the cache costs a tenth of a new one with the Anthropic models, and a token of the strong tier costs several times one of the standard tier. A total alone cannot say what a run cost, nor where a cache would save the most.

**Cause.** The ledger has the parts, but no report adds them up by model, and the price table of spec 24 knows one input price per model.

## 2. The split

For every model, summed from the run's ledger over every resume:

| Field | What it is |
|---|---|
| `calls` | the model calls |
| `input_new` | `tokens_in` less `tokens_cached`: new input, with what was written to the cache |
| `input_cached` | `tokens_cached`: input read from the cache |
| `output` | `tokens_out` |

- **The run report** (`code/reports/RUN-####.json`): the call totals (`calls`) gain the dimension `model`, beside stage, role, slice and cause. The Excel report lists them in its sheet AI呼び出し (区分 モデル).
- **The printed summary** of `masterba run impl` and the dashboard job result gain `tokens`: the sums of the three kinds for the run and the same per model.
- **While the run runs**, the line that says a slice is green gives what the slice cost: `RUN-0005 SL-03: green (412000 tokens: 350000 new, 40000 cached, 22000 out)`.

The budget and the limits of spec 55 still count every token alike.

## 3. What it cost

When the work tree has a price table (`.masterba/prices.json`, spec 24 section 4), the report adds `cost`: the currency, the total and the cost per model.

- A price may give `cache_read`, the price per million input tokens read from the cache. A model without it has its cached tokens priced as input, and the report names it under `cache_priced_as_input`, so the cost is not lower than it was.
- A model without a price is named under `unpriced`; its tokens are in no total.
- The admin dashboard prices what it did before: its usage ledger has no cached part.
- The Excel report lists the cost per model in its sheet トークン (区分 費用).

## 4. What is not changed

- The budget and the limits count tokens, not money.
- The admin console's price form does not show `cache_read` yet; it is set in `prices.json`.

## 5. Tests

- `tests/impl/test_run_ledger.py`: the totals by model, the split by kind for the run and per model.
- `tests/accounts/test_prices.py`: `cache_read` is read and written, refused out of range, and used for cached tokens; without it they are priced as input.
- `tests/pipeline/test_impl_tokens.py`: the report's calls by model, `cost` with a price table, an unpriced model, a model priced without `cache_read`, no `cost` without a table; the summary's `tokens`; the line of a green slice; the Excel rows.
