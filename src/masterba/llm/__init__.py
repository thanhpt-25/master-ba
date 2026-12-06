"""Model access behind a thin protocol so tests run offline."""

from masterba.llm.anthropic_client import DEFAULT_MODEL, AnthropicLLM
from masterba.llm.base import LLM, LLMConfigError, LLMError, LLMOutputError, LLMResult
from masterba.llm.claude_code import ClaudeCodeLLM
from masterba.llm.factory import make_llm
from masterba.llm.fake import FakeLLM
from masterba.llm.metered import Meter, MeteredLLM, UsageLimitError

__all__ = [
    "DEFAULT_MODEL",
    "LLM",
    "AnthropicLLM",
    "ClaudeCodeLLM",
    "FakeLLM",
    "LLMConfigError",
    "LLMError",
    "LLMOutputError",
    "LLMResult",
    "Meter",
    "MeteredLLM",
    "UsageLimitError",
    "make_llm",
]
