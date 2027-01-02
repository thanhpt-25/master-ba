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

    The call still used tokens; they are carried so the run can charge them. `cut` says the
    answer ran out of output tokens (spec 73 section 2: a writer may then write in parts), and
    `estimated` that a count was estimated because the endpoint did not report it (section 5).
    """

    def __init__(
        self,
        message: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        *,
        cut: bool = False,
        estimated: bool = False,
    ) -> None:
        super().__init__(message)
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.cut = cut
        self.estimated = estimated


@dataclass(frozen=True)
class LLMResult(Generic[T]):
    value: T
    input_tokens: int
    output_tokens: int
    cached_tokens: int = 0  # of `input_tokens`, those read from the prompt cache
    estimated: bool = False  # spec 73 section 5: a count the endpoint did not report


class LLM(Protocol):
    def generate(
        self, *, system: str, user: str, output: type[T], tool_name: str
    ) -> LLMResult[T]: ...
