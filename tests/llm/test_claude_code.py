"""Spec 42: Claude through a signed-in Claude Code CLI."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from factories import draft_for
from masterba.agents import BrdDraft
from masterba.llm import (
    AnthropicLLM,
    ClaudeCodeLLM,
    LLMConfigError,
    LLMError,
    LLMOutputError,
    make_llm,
)

DRAFT = draft_for("login_system.txt")
USAGE = {
    "input_tokens": 5,
    "cache_creation_input_tokens": 100,
    "cache_read_input_tokens": 20,
    "output_tokens": 40,
}


class Runner:
    def __init__(self, stdout: str = "", code: int = 0, error: Exception | None = None) -> None:
        self.stdout, self.code, self.error = stdout, code, error
        self.calls: list[tuple[list[str], str, str, float]] = []

    def __call__(
        self, args: list[str], stdin: str, cwd: str, timeout: float
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((args, stdin, cwd, timeout))
        assert Path(cwd).is_dir()
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(args, self.code, self.stdout, "boom")


def answer(**fields: Any) -> str:
    return json.dumps({"type": "result", "is_error": False, "usage": USAGE, **fields})


def call(llm: ClaudeCodeLLM) -> Any:
    return llm.generate(system="SYS", user="USER", output=BrdDraft, tool_name="submit_brd")


def test_the_prefix_picks_the_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    chosen = make_llm("claude-code:sonnet")
    assert isinstance(chosen, ClaudeCodeLLM)
    assert chosen.command("s", {})[3] == "sonnet"
    assert isinstance(make_llm("claude-sonnet-5-5"), AnthropicLLM)


def test_the_command_has_no_tools_and_the_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASTERBA_CLAUDE_BIN", "/opt/claude")
    runner = Runner(answer(structured_output=DRAFT.model_dump(mode="json")))
    result = call(ClaudeCodeLLM("sonnet", runner=runner, timeout=42))
    args, stdin, _, timeout = runner.calls[0]
    assert args[:6] == ["/opt/claude", "-p", "--model", "sonnet", "--output-format", "json"]
    assert json.loads(args[args.index("--json-schema") + 1]) == BrdDraft.model_json_schema()
    assert args[args.index("--system-prompt") + 1] == "SYS"
    assert args[args.index("--tools") + 1] == ""
    flags = (
        "--no-session-persistence",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--safe-mode",
    )
    for flag in flags:
        assert flag in args
    assert (stdin, timeout) == ("USER", 42)
    assert result.value == DRAFT
    assert (result.input_tokens, result.output_tokens) == (125, 40)


def test_a_json_result_is_used_when_structured_output_is_missing() -> None:
    runner = Runner(answer(result=json.dumps(DRAFT.model_dump(mode="json"))))
    assert call(ClaudeCodeLLM("sonnet", runner=runner, timeout=1)).value == DRAFT


@pytest.mark.parametrize(
    ("stdout", "code", "message"),
    [
        (json.dumps({"is_error": True, "result": "rate limited"}), 1, "claude: rate limited"),
        (json.dumps({"is_error": False, "result": "x"}), 2, "claude: x"),
        ("not json", 1, "claude exited 1: boom"),
    ],
)
def test_failures_are_llm_errors(stdout: str, code: int, message: str) -> None:
    with pytest.raises(LLMError, match=message):
        call(ClaudeCodeLLM("sonnet", runner=Runner(stdout, code), timeout=1))


def test_a_timeout_is_an_llm_error() -> None:
    runner = Runner(error=subprocess.TimeoutExpired("claude", 1))
    with pytest.raises(LLMError, match="timed out"):
        call(ClaudeCodeLLM("sonnet", runner=runner, timeout=1))


def test_a_missing_program_is_a_configuration_error() -> None:
    runner = Runner(error=FileNotFoundError("claude"))
    with pytest.raises(LLMConfigError, match="not found"):
        call(ClaudeCodeLLM("sonnet", runner=runner, timeout=1))


def test_output_that_does_not_fit_keeps_the_tokens() -> None:
    runner = Runner(answer(structured_output={"requirements": "nope"}))
    with pytest.raises(LLMOutputError, match="does not fit BrdDraft") as caught:
        call(ClaudeCodeLLM("sonnet", runner=runner, timeout=1))
    assert (caught.value.input_tokens, caught.value.output_tokens) == (125, 40)


def test_no_structured_output_at_all_is_an_output_error() -> None:
    runner = Runner(answer(result="I cannot do that"))
    with pytest.raises(LLMOutputError, match="no structured output"):
        call(ClaudeCodeLLM("sonnet", runner=runner, timeout=1))


def test_the_default_runner_runs_a_program(tmp_path: Path) -> None:
    from masterba.llm.claude_code import _run

    done = _run(["cat"], "hello", str(tmp_path), 5)
    assert done.stdout == "hello"


@pytest.mark.parametrize(
    ("message", "waits"),
    [
        ("API Error: 529 overloaded_error", [15.0, 30.0, 60.0]),
        ("API Error (502 Bad Gateway)", [15.0, 30.0, 60.0]),
        ("API Error: Connection error.", [15.0, 30.0, 60.0]),
        ("Claude usage limit reached", []),
        ("API Error: 429 rate_limit_error: 500 requests", []),
        ("API Error: 400 invalid_request_error", []),
    ],
)
def test_only_an_outage_is_waited_for(message: str, waits: list[float]) -> None:
    """Spec 51 section 3: a used-up quota lasts hours."""
    slept: list[float] = []
    runner = Runner(json.dumps({"is_error": True, "result": message}), 1)
    with pytest.raises(LLMError, match="claude: "):
        call(ClaudeCodeLLM("sonnet", runner=runner, timeout=1, sleep=slept.append))
    assert slept == waits
    assert len(runner.calls) == len(waits) + 1


def test_the_answer_after_an_outage_counts() -> None:
    runner = Runner(json.dumps({"is_error": True, "result": "API Error: 503"}), 1)

    def recover(_: float) -> None:
        runner.stdout, runner.code = answer(structured_output=DRAFT.model_dump(mode="json")), 0

    assert call(ClaudeCodeLLM("s", runner=runner, timeout=1, sleep=recover)).value == DRAFT
