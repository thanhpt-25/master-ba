"""One small forced-tool request that shows whether a model answers (spec 47 section 3)."""

import threading
import time
from collections.abc import Callable, Sequence

from pydantic import BaseModel

from masterba.llm.base import LLM, LLMError, LLMOutputError

PROBE_TOOL = "submit_ready"
PROBE_SECONDS = 60.0
PROBE_TRIES = 2  # an answer that cannot be read is asked for once more


class ProbeAnswer(BaseModel):
    ready: bool


def _ask(make: Callable[[], LLM]) -> str | None:
    """None when the model answered with the tool, else what went wrong."""
    problem = ""
    for _ in range(PROBE_TRIES):
        try:
            make().generate(
                system="Answer with the tool only.",
                user="Call the tool with ready set to true.",
                output=ProbeAnswer,
                tool_name=PROBE_TOOL,
            )
            return None
        except LLMOutputError as error:
            problem = f"its answer could not be read: {error}"
        except LLMError as error:
            return str(error)
    return problem


def probe_models(
    names: Sequence[str], make: Callable[[str], LLM], seconds: float = PROBE_SECONDS
) -> dict[str, str]:
    """Ask every model at the same time; returns the ones that do not answer, with the reason."""
    found: dict[str, str | None] = {}

    def ask(name: str) -> None:
        try:
            found[name] = _ask(lambda: make(name))
        except Exception as error:  # noqa: BLE001  a client that breaks is not usable either
            found[name] = f"{type(error).__name__}: {error}"

    # daemon threads: a request that hangs does not hold the command
    threads = [threading.Thread(target=ask, args=(name,), daemon=True) for name in names]
    end = time.monotonic() + seconds
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(max(0.0, end - time.monotonic()))
    out: dict[str, str] = {}
    for name in names:
        problem = found.get(name, f"no answer within {seconds:g} seconds")
        if problem is not None:
            out[name] = problem
    return out


__all__ = ["PROBE_SECONDS", "PROBE_TOOL", "ProbeAnswer", "probe_models"]
