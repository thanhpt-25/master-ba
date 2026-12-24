# Spec 42 — Reach Claude through a signed-in Claude Code

Status: v0.1 (2026-12-06), asked for by the owner in the thread ("run it with Sonnet 5.5"). Sources: [03-requirements-analyst-agent.md](03-requirements-analyst-agent.md) section 4 (the `LLM` protocol), [40-rate-limit-retry.md](40-rate-limit-retry.md).

## Goal

Let a run use Claude models through the Claude Code CLI that is already signed in on the machine, without an API key or a gateway. On 2026-12-05 and 06 the measurement of spec 38 could not run: the local gateway had no Sonnet 5.5 route and its other strong routes were rate limited or broken, while Claude Code on the same Mac was signed in to the owner's account.

## 1. Choosing the backend

A model name that starts with `claude-code:` selects the new backend; the rest is the model passed to the CLI (`claude-code:sonnet`, `claude-code:claude-sonnet-5-5`, `claude-code:opus`). Any other name keeps `AnthropicLLM`. The choice is made in one place, `masterba.llm.make_llm(model)`, used by the CLI and the server for `--model`, `--test-model`, `--qa-model` and `MASTERBA_MODEL` / `MASTERBA_QA_MODEL` / `MASTERBA_TEST_MODEL`.

## 2. One call

`ClaudeCodeLLM.generate` runs, in an empty temporary folder (so no project instructions are read):

`claude -p --model <m> --output-format json --json-schema <the output model's JSON schema> --system-prompt <system> --tools "" --no-session-persistence --strict-mcp-config --disable-slash-commands --safe-mode`

with the user prompt on standard input. No tools, no MCP servers, no saved session. `--safe-mode` leaves out what the person set up for their own work (their `CLAUDE.md`, plugins, hooks); the sign-in stays. Without it that text went along with every call: 25,900 tokens for a two-word question instead of 1,400 (measured 2026-12-24, Claude Code 2.1.337), and it could steer the agents. A CLI that does not know the flag refuses the call; update Claude Code. `MASTERBA_CLAUDE_BIN` names the program (default `claude`). The time limit is `MASTERBA_REQUEST_TIMEOUT` (spec 11).

## 3. The answer

The CLI prints one JSON object. The value is its `structured_output` (or, when that is missing, its `result` parsed as JSON) validated against the output model. Tokens are `usage.input_tokens + cache_creation_input_tokens + cache_read_input_tokens` and `usage.output_tokens`.

- `is_error: true`, a non-zero exit, a timeout or output that is not JSON raise `LLMError` with the CLI's message (so the run escalates with its checkpoint and can be resumed).
- A missing program raises `LLMConfigError`.
- A value that does not fit the model raises `LLMOutputError` with the tokens used.

## Non-goals

No streaming, no prompt caching control, no use of Claude Code's tools. Usage limits of the signed-in account apply as they are; the CLI is not metered by MasterBA beyond the usual token count.

## Acceptance criteria

1. `make_llm("claude-code:sonnet")` returns a `ClaudeCodeLLM` for model `sonnet`; any other name returns an `AnthropicLLM`.
2. The command line has the flags of section 2, the schema of the output model, the system prompt, and the user prompt on standard input; it runs in a temporary folder.
3. `structured_output` (or a JSON `result`) becomes the value, with the token sums of section 3.
4. `is_error`, a non-zero exit, a timeout and non-JSON output raise `LLMError`; a missing program raises `LLMConfigError`; a value that does not fit raises `LLMOutputError`.
5. Tests use a fake runner (no real CLI); `uv run pytest`, `ruff`, `mypy` pass; README and `11-code-map` describe the backend.
