# Spec 40 — Wait and retry when the model endpoint is rate limited

Status: v0.1 (2026-12-05), approved by the owner in the thread. Sources: [11-hardening.md](11-hardening.md) section 1.6, [37-early-stop.md](37-early-stop.md), [38-patch-revisions.md](38-patch-revisions.md).

## Goal

One short rate limit should not end a run. On 2026-12-05 the Basic Design measurement of spec 38 (RUN-0026) escalated three times in round 1 because the gateway answered the QA call with `429 model_cooldown` and `reset_seconds: 60`. The Anthropic SDK retries twice with a backoff of a few seconds, which is shorter than the cooldown, and `AnthropicLLM.generate` then turns the error into `LLMError`, which escalates the run (spec 11 section 1.6). Each time the run had to be resumed by hand.

## 1. Which errors are retried

`AnthropicLLM.generate` retries a request that failed with:

- `RateLimitError` (HTTP 429),
- `OverloadedError` (HTTP 529),
- `ServiceUnavailableError` (HTTP 503).

Every other API error, a timeout and a connection error keep today's behaviour (the SDK's own retries, then `LLMError`). Output errors (`LLMOutputError`) are never retried here; spec 37 handles them.

## 2. How long to wait

The wait before the next attempt is the first of these that is present:

1. the endpoint's hint in the error body: `retry_after` (an ISO 8601 time, the wait is that time minus now) or `reset_seconds`, at the top level or under `error`;
2. the `retry-after-ms` or `retry-after` response header (seconds);
3. a backoff of 15, 30, 60 seconds for attempts 1, 2, 3.

One second is added to a hint, and a wait is never below one second. If a wait would be longer than 300 seconds (a quota that resets in hours), the client does not wait: it raises `LLMError` at once, so the run escalates with its checkpoint as today and can be resumed later.

## 3. How many times

At most `MASTERBA_RATE_LIMIT_RETRIES` retries per request, default 3 (0 turns retrying off; a value that is not a whole number of 0 or more is a configuration error). When the last attempt fails, the `LLMError` message is the endpoint's error followed by `(after N retries)`. A failed attempt used no tokens, so nothing is charged for it. Each wait is logged as a warning with the error type and the wait in seconds.

## Non-goals

No retry inside the team loop and no change to escalation, checkpoints or the round count. No retry of output errors. No shared limiter across parallel jobs.

## Acceptance criteria

1. A 429 whose body says `reset_seconds: 60` is retried after 61 seconds and the call returns the result of the next attempt.
2. A `retry_after` time in the body, and a `retry-after` header, set the wait; without a hint the waits are 15, 30, 60 seconds.
3. After `MASTERBA_RATE_LIMIT_RETRIES` failed retries the client raises `LLMError` ending with `(after N retries)`; with 0 it raises at the first failure.
4. A hint above 300 seconds raises at once without waiting. A 400 error is not retried.
5. Tests use an injected sleep and clock (no real waiting); `uv run pytest`, `ruff`, `mypy` pass; `11-code-map` lists the variable.
