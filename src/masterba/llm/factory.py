"""Pick the model backend from the model name (spec 42 section 1)."""

from masterba.llm.anthropic_client import AnthropicLLM
from masterba.llm.base import LLM
from masterba.llm.claude_code import PREFIX, ClaudeCodeLLM


def make_llm(model: str) -> LLM:
    if model.startswith(PREFIX):
        return ClaudeCodeLLM(model[len(PREFIX) :])
    return AnthropicLLM(model)
