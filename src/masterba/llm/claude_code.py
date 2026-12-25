"""Claude through a signed-in Claude Code CLI (spec 42)."""

import json
import logging
import os
import re
import subprocess
import tempfile
import time
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from masterba.llm.anthropic_client import (
    BACKOFF_SECONDS,
    REQUEST_TIMEOUT_SECONDS,
    TIMEOUT_ENV,
    _positive,
    _retries,
)
from masterba.llm.base import LLMConfigError, LLMError, LLMOutputError, LLMResult, T

PREFIX = "claude-code:"
BIN_ENV = "MASTERBA_CLAUDE_BIN"
# Spec 51 section 3: the endpoint failed for a while. A used-up quota is not in here.
_OUTAGE = re.compile(
    r"API Error:?\s*(Repeated\s+)?\(?(500|502|503|504|529)\b"
    r"|API Error[^\n]*(overloaded|connection|ECONNRESET)",
    re.IGNORECASE,
)

log = logging.getLogger(__name__)

Runner = Callable[[list[str], str, str, float], subprocess.CompletedProcess[str]]


def _run(args: list[str], stdin: str, cwd: str, timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, input=stdin, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False
    )


def _tokens(usage: Any) -> tuple[int, int]:
    if not isinstance(usage, dict):
        return 0, 0
    read = sum(
        int(usage.get(key) or 0)
        for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    )
    return read, int(usage.get("output_tokens") or 0)


class ClaudeCodeLLM:
    def __init__(
        self,
        model: str,
        runner: Runner = _run,
        timeout: float | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._model = model
        self._runner = runner
        self._sleep = sleep
        self._retries = _retries()
        self._timeout = (
            timeout if timeout is not None else _positive(TIMEOUT_ENV, REQUEST_TIMEOUT_SECONDS)
        )
        self._bin = os.environ.get(BIN_ENV, "").strip() or "claude"

    def command(self, system: str, schema: dict[str, Any]) -> list[str]:
        return [
            self._bin,
            "-p",
            "--model",
            self._model,
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(schema, ensure_ascii=False),
            "--system-prompt",
            system,
            "--tools",
            "",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--disable-slash-commands",
            # No personal CLAUDE.md, plugins or hooks: they add ~24k input tokens per call.
            "--safe-mode",
        ]

    def _ask(self, args: list[str], user: str) -> dict[str, Any]:
        """The CLI's answer; an outage of the endpoint is waited for (spec 51 section 3)."""
        attempt = 0
        while True:
            try:
                return self._ask_once(args, user)
            except LLMConfigError:
                raise
            except LLMError as exc:
                if attempt >= self._retries or not _OUTAGE.search(str(exc)):
                    raise
                wait = BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)]
                attempt += 1
                log.warning("%s; retry %d in %.0fs", exc, attempt, wait)
                self._sleep(wait)

    def _ask_once(self, args: list[str], user: str) -> dict[str, Any]:
        try:
            with tempfile.TemporaryDirectory(prefix="masterba-claude-") as folder:
                done = self._runner(args, user, folder, self._timeout)
        except FileNotFoundError as exc:
            raise LLMConfigError(
                f"{self._bin} not found; install Claude Code or set {BIN_ENV}"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise LLMError(
                f"model request failed: claude timed out after {self._timeout:.0f}s"
            ) from exc
        try:
            answer = json.loads(done.stdout)
        except json.JSONDecodeError:
            answer = None
        if not isinstance(answer, dict):
            detail = (done.stderr or done.stdout).strip()[:500]
            raise LLMError(f"model request failed: claude exited {done.returncode}: {detail}")
        if answer.get("is_error") or done.returncode != 0:
            message = str(answer.get("result") or done.stderr.strip() or "unknown error")[:500]
            raise LLMError(f"model request failed: claude: {message}")
        return answer

    def generate(self, *, system: str, user: str, output: type[T], tool_name: str) -> LLMResult[T]:
        answer = self._ask(self.command(system, output.model_json_schema()), user)
        used = _tokens(answer.get("usage"))
        value: Any = answer.get("structured_output")
        if value is None:
            try:
                value = json.loads(str(answer.get("result", "")))
            except json.JSONDecodeError as exc:
                raise LLMOutputError(
                    f"claude returned no structured output for {tool_name}", *used
                ) from exc
        try:
            parsed = output.model_validate(value)
        except ValidationError as exc:
            raise LLMOutputError(
                f"model output does not fit {output.__name__}: {exc}", *used
            ) from exc
        usage = answer.get("usage")
        cached = usage.get("cache_read_input_tokens") if isinstance(usage, dict) else 0
        return LLMResult(parsed, *used, int(cached or 0))
