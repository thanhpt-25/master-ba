"""LLM access protocol (specs/03-requirements-analyst-agent.md section 4)."""

from dataclasses import dataclass
from typing import Generic, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

# A line of a user prompt: what stands before it, and the system prompt, is the same over
# several calls (spec 47 section 6.4). A client that can cache marks both ends; the others send
# the line as it is.
STABLE_END = "<!-- end of the stable part -->"


def mark_stable(stable: str, rest: str = "") -> str:
    """A user prompt whose `stable` part is the same over several calls (spec 71).

    The stable part ends with a blank line before the mark, with or without `rest`, so the part
    a client caches is the same text in the first call and in the calls after it.
    """
    marked = f"{stable}\n\n{STABLE_END}"
    return f"{marked}\n\n{rest}" if rest else marked


class LLMError(Exception):
    """Base class for model-access failures."""


class LLMConfigError(LLMError):
    """The client cannot be set up (for example a missing API key)."""


class LLMOutputError(LLMError):
    """The model returned nothing usable or output that does not fit the schema.

    The call still used tokens; they are carried so the run can charge them.
    """

    def __init__(self, message: str, input_tokens: int = 0, output_tokens: int = 0) -> None:
        super().__init__(message)
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


@dataclass(frozen=True)
class LLMResult(Generic[T]):
    value: T
    input_tokens: int
    output_tokens: int
    cached_tokens: int = 0  # of `input_tokens`, those read from the prompt cache


class LLM(Protocol):
    def generate(
        self, *, system: str, user: str, output: type[T], tool_name: str
    ) -> LLMResult[T]: ...
