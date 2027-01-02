"""Token counts a gateway did not report, estimated from the text (spec 73 section 5).

Some gateways report 0 output tokens, or nearly 0, for an answer of thousands of words, so a
run's budget, the usage ledger and the benchmark's cost would read far too low. A count that is
less than a quarter of the estimate is replaced by the estimate and the call is marked as
estimated. The estimate is rough on purpose (about 4 characters a token for ASCII text, 1.5 for
other scripts), so it is never mistaken for a count: Claude's own counts are never below it.
"""

import json
import math
import os
from typing import Any

ESTIMATE_ENV = "MASTERBA_TOKEN_ESTIMATE"  # `off` keeps the reported counts as they are
TRUST_SHARE = 4  # a count below estimate / TRUST_SHARE is not believed


def estimate_tokens(text: str) -> int:
    """A rough token count of `text`: 4 ASCII characters or 1.5 other characters a token."""
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    other = len(text) - ascii_chars
    return math.ceil(ascii_chars / 4 + other / 1.5)


def enabled() -> bool:
    return os.environ.get(ESTIMATE_ENV, "").strip().lower() != "off"


def answer_text(blocks: list[Any]) -> str:
    """The text a model wrote in an answer: its text blocks and its tool inputs as JSON."""
    parts: list[str] = []
    for block in blocks:
        kind = getattr(block, "type", None)
        if kind == "text":
            parts.append(str(getattr(block, "text", "")))
        elif kind == "tool_use":
            parts.append(json.dumps(getattr(block, "input", None), ensure_ascii=False))
    return "\n".join(parts)


def checked(reported: int, estimate: int) -> tuple[int, bool]:
    """The count to charge and whether it is the estimate."""
    if enabled() and estimate > 0 and reported * TRUST_SHARE < estimate:
        return estimate, True
    return reported, False


__all__ = ["ESTIMATE_ENV", "answer_text", "checked", "enabled", "estimate_tokens"]
