"""Text that shows a place to write (spec 58 sections 4 and 5)."""

import re

_MARKER = re.compile(
    r"[〇○]{2,}|[×✕]{2,}|[XＸxｘ]{3,}|[＿_]{3,}|[<＜]\s*記入\s*[>＞]|【\s*記入\s*】|[（(]\s*記入\s*[）)]"
)
TAG = re.compile(r"\{\{\s*([^{}]*?)\s*\}\}|\{%\s*([^{}]*?)\s*%\}")
_INSTRUCTION = re.compile(
    r"を(?:記載|記述|記入)(?:する|します|すること|してください|して下さい)|"
    r"(?:記載|記入|記述)して(?:ください|下さい)|【\s*記載要領\s*】|[（(]\s*記載例\s*[）)]"
)
_SNAKE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")


def has_marker(text: str) -> bool:
    return bool(_MARKER.search(text))


def tags(text: str) -> list[str]:
    """The names inside `{{ }}` and `{% %}` tags, in order (empty names are dropped)."""
    found: list[str] = []
    for match in TAG.finditer(text):
        name = (match.group(1) or match.group(2) or "").strip()
        if name:
            found.append(name)
    return found


def is_instruction(text: str) -> bool:
    return bool(_INSTRUCTION.search(text))


def is_snake_key(text: str) -> bool:
    return bool(_SNAKE.match(text))
