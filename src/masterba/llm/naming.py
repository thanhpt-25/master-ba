"""The name of the model a client sends to, looked up through the wrappers (spec 64 s. 2)."""

from typing import Any

_NAMES = ("model", "_model")
_INNER = ("inner", "_inner", "llm", "_llm")
_DEPTH = 10


def model_name(llm: Any) -> str:
    """The first model name on the way to the client, or "" when none says one (FakeLLM)."""
    seen = 0
    while llm is not None and seen < _DEPTH:
        for attr in _NAMES:
            value = getattr(llm, attr, None)
            if isinstance(value, str) and value:
                return value
        llm = next((getattr(llm, a) for a in _INNER if getattr(llm, a, None) is not None), None)
        seen += 1
    return ""


__all__ = ["model_name"]
