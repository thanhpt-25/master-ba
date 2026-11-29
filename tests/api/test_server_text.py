"""The dashboard translates refusals by template (spec 19 section 15); keep them in step."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = re.compile(r'N_\(("(?:[^"\\]|\\.)*")\)')


def _block(name: str) -> list[str]:
    text = (ROOT / "frontend" / "api.js").read_text(encoding="utf-8")
    body = text.split(f"export const {name} = [", 1)[1].split("];", 1)[0]
    return [json.loads(m.group(1)) for m in TEMPLATE.finditer(body)]


def _source() -> str:
    return "\n".join(
        p.read_text(encoding="utf-8") for p in (ROOT / "src" / "masterba").rglob("*.py")
    )


def test_every_fixed_refusal_is_still_sent_by_the_server() -> None:
    source = _source()
    gone = [text for text in _block("SERVER_TEXT") if text not in source]
    assert gone == []


def test_every_refusal_template_still_matches_server_text() -> None:
    source = _source()
    gone = []
    for template in _block("SERVER_PATTERNS"):
        pieces = [p.strip(" ;:().") for p in re.split(r"\{\w+\}", template)]
        if any(piece and piece not in source for piece in pieces):
            gone.append(template)
    assert gone == []
