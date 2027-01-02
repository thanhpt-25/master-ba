"""Anthropic Messages API adapter: one forced tool call returns the structured output."""

import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import anthropic
from pydantic import ValidationError

from masterba.llm.base import STABLE_END, LLMConfigError, LLMError, LLMOutputError, LLMResult, T

DEFAULT_MODEL = "claude-sonnet-5-5"
API_KEY_ENV = "ANTHROPIC_API_KEY"
REQUEST_TIMEOUT_SECONDS = 600.0  # spec 33 section 7
MAX_TOKENS = 32000  # deeper design items need room (spec 33 section 7)
MAX_TOKENS_CEILING = 64000  # one retry with more room when a model thinks until the cut
TIMEOUT_ENV = "MASTERBA_REQUEST_TIMEOUT"
DEADLINE_ENV = "MASTERBA_REQUEST_DEADLINE"
REQUEST_DEADLINE_SECONDS = 900.0  # spec 44 section 10.49
DEADLINE_TRIES = 2
MAX_TOKENS_ENV = "MASTERBA_MAX_TOKENS"
PROMPT_CACHE_ENV = "MASTERBA_PROMPT_CACHE"  # `off` for a gateway that refuses the marks
RETRIES_ENV = "MASTERBA_RATE_LIMIT_RETRIES"
RATE_LIMIT_RETRIES = 3  # spec 40 section 3
BACKOFF_SECONDS = (15.0, 30.0, 60.0)  # spec 40 section 2, without a hint
MAX_WAIT_SECONDS = 300.0  # a longer hint escalates at once
RETRYABLE = (
    anthropic.RateLimitError,
    anthropic.OverloadedError,
    anthropic.ServiceUnavailableError,
    # Spec 51 section 3: an endpoint that fails for a while costs a wait, not the run.
    anthropic.InternalServerError,
    anthropic.DeadlineExceededError,
    anthropic.APIConnectionError,
)

log = logging.getLogger(__name__)


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """The schema with every local `$ref` replaced by its definition.

    Some gateways drop `$defs`, so the model never sees nested fields and invents
    its own keys. A recursive schema cannot be inlined and is returned as it is.
    """
    defs = schema.get("$defs", {})

    def walk(node: Any, seen: tuple[str, ...]) -> Any:
        if isinstance(node, list):
            return [walk(item, seen) for item in node]
        if not isinstance(node, dict):
            return node
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            name = ref.removeprefix("#/$defs/")
            if name in seen:
                raise RecursionError(name)
            extra = {k: v for k, v in node.items() if k != "$ref"}
            return {**walk(defs[name], (*seen, name)), **walk(extra, seen)}
        return {k: walk(v, seen) for k, v in node.items() if k != "$defs"}

    try:
        inlined: dict[str, Any] = walk(schema, ())
        return inlined
    except RecursionError:
        return schema


def _positive(name: str, default: float) -> float:
    """A positive number from the environment, or `default` when the variable is unset."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        value = 0.0
    if value <= 0:
        raise LLMConfigError(f"{name} must be a positive number, got {raw!r}")
    return value


def _retries() -> int:
    raw = os.environ.get(RETRIES_ENV, "").strip()
    if not raw:
        return RATE_LIMIT_RETRIES
    if not raw.isdigit():
        raise LLMConfigError(f"{RETRIES_ENV} must be a whole number of 0 or more, got {raw!r}")
    return int(raw)


def _prompt(system: str, user: str) -> tuple[Any, Any]:
    """The system prompt and the user content, marked for the cache where the caller says so."""
    head, mark, tail = user.partition(STABLE_END)
    if not mark or os.environ.get(PROMPT_CACHE_ENV, "").strip().lower() == "off":
        return system, user
    cache = {"cache_control": {"type": "ephemeral"}}
    content: list[dict[str, Any]] = []
    if head.strip():
        content.append({"type": "text", "text": head, **cache})
    if tail.strip() or not content:  # spec 71: a prompt that ends with the line sends its head only
        content.append({"type": "text", "text": tail.strip() or "(nothing more)"})
    return [{"type": "text", "text": system, **cache}], content


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _hint(exc: anthropic.APIError, now: datetime) -> float | None:
    """The wait the endpoint asks for, in seconds (spec 40 section 2), or None."""
    body = exc.body if isinstance(exc.body, dict) else {}
    for scope in (body, body.get("error")):
        if not isinstance(scope, dict):
            continue
        at = scope.get("retry_after")
        if isinstance(at, str):
            try:
                when = datetime.fromisoformat(at.replace("Z", "+00:00"))
            except ValueError:
                when = None
            if when is not None:
                if when.tzinfo is None:
                    when = when.replace(tzinfo=UTC)
                return (when - now).total_seconds() + 1.0
        seconds = _number(scope.get("reset_seconds"))
        if seconds is not None:
            return seconds + 1.0
    headers = getattr(getattr(exc, "response", None), "headers", None) or {}
    millis = _number(headers.get("retry-after-ms"))
    if millis is not None:
        return millis / 1000.0 + 1.0
    seconds = _number(headers.get("retry-after"))
    if seconds is not None:
        return seconds + 1.0
    return None


class AnthropicLLM:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        max_tokens: int | None = None,
        client: Any = None,
        timeout: float | None = None,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        # A large intake needs more for the design tester calls (spec 11 section 1.6).
        if timeout is None:
            timeout = _positive(TIMEOUT_ENV, REQUEST_TIMEOUT_SECONDS)
        if max_tokens is None:
            max_tokens = int(_positive(MAX_TOKENS_ENV, MAX_TOKENS))
        self._model = model
        self._max_tokens = max_tokens
        if client is None:
            api_key = os.environ.get(API_KEY_ENV)
            if not api_key:
                raise LLMConfigError(f"{API_KEY_ENV} is not set")
            client = anthropic.Anthropic(api_key=api_key, timeout=timeout)
        self._client = client
        self._retries = _retries()
        self._sleep = sleep
        self._now = now

    def _send(self, **kwargs: Any) -> Any:
        """One request with a total deadline; tried twice (spec 44 section 10.49)."""
        deadline = _positive(DEADLINE_ENV, REQUEST_DEADLINE_SECONDS)
        for _ in range(DEADLINE_TRIES):
            box: dict[str, Any] = {}

            def call(box: dict[str, Any] = box) -> None:
                try:
                    box["response"] = self._client.messages.create(**kwargs)
                except BaseException as exc:  # handed back to the caller's thread
                    box["error"] = exc

            worker = threading.Thread(target=call, daemon=True)
            worker.start()
            worker.join(deadline)
            if worker.is_alive():
                log.warning("model request gave no answer within %.0fs; abandoned", deadline)
                continue
            if "error" in box:
                raise box["error"]
            return box["response"]
        raise LLMError(
            f"model request failed: no answer within {deadline:.0f} seconds "
            f"({DEADLINE_TRIES} tries)"
        )

    def _create(self, **kwargs: Any) -> Any:
        """Send one request, waiting and retrying on a rate limit or an outage (specs 40, 51)."""
        attempt = 0
        while True:
            try:
                return self._send(**kwargs)
            except anthropic.APITimeoutError as exc:  # bounded by the deadline, not repeated
                raise LLMError(f"model request failed: {type(exc).__name__}: {exc}") from exc
            except RETRYABLE as exc:
                if attempt >= self._retries:
                    suffix = f" (after {attempt} retries)" if attempt else ""
                    raise LLMError(
                        f"model request failed: {type(exc).__name__}: {exc}{suffix}"
                    ) from exc
                hint = _hint(exc, self._now())
                if hint is None:
                    wait = BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)]
                else:
                    wait = max(hint, 1.0)
                if wait > MAX_WAIT_SECONDS:
                    raise LLMError(
                        f"model request failed: {type(exc).__name__}: {exc}"
                        f" (wait of {wait:.0f}s is too long to retry)"
                    ) from exc
                attempt += 1
                log.warning("%s; retry %d in %.0fs", type(exc).__name__, attempt, wait)
                self._sleep(wait)
            except anthropic.APIError as exc:
                raise LLMError(f"model request failed: {type(exc).__name__}: {exc}") from exc

    def generate(self, *, system: str, user: str, output: type[T], tool_name: str) -> LLMResult[T]:
        tool = {
            "name": tool_name,
            "description": f"Submit the result as a {output.__name__} object.",
            "input_schema": inline_refs(output.model_json_schema()),
        }
        limit = self._max_tokens
        spent_in = spent_out = cached = 0
        system_param, content = _prompt(system, user)
        while True:
            response = self._create(
                model=self._model,
                max_tokens=limit,
                system=system_param,
                messages=[{"role": "user", "content": content}],
                tools=[tool],
                tool_choice={"type": "tool", "name": tool_name},
            )
            block = next(
                (b for b in response.content if b.type == "tool_use" and b.name == tool_name),
                None,
            )
            read = getattr(response.usage, "cache_read_input_tokens", None) or 0
            written = getattr(response.usage, "cache_creation_input_tokens", None) or 0
            # `input_tokens` leaves the cached part out; the budget counts all of it
            spent_in += response.usage.input_tokens + read + written
            cached += read
            spent_out += response.usage.output_tokens
            # Spec 51 section 2: a tool call that was begun and cut is no answer either
            cut = getattr(response, "stop_reason", None) == "max_tokens"
            if cut and limit < MAX_TOKENS_CEILING:
                # Spec 45 section 6: ask once more with more room instead of counting a lost
                # attempt.
                limit = min(limit * 2, MAX_TOKENS_CEILING)
                log.warning("model output cut at max_tokens in %s; retry with %d", tool_name, limit)
                continue
            break
        used = (spent_in, spent_out)
        if cut:
            when = "before it called" if block is None else "inside its call of"
            raise LLMOutputError(
                f"model ran out of output tokens ({limit}) {when} {tool_name}", *used
            )
        if block is None:
            raise LLMOutputError(f"model did not call {tool_name}", *used)
        try:
            value = output.model_validate(block.input)
        except ValidationError as exc:
            message = f"model output does not fit {output.__name__}: {exc}"
            raise LLMOutputError(message, *used) from exc
        return LLMResult(value, *used, cached)
