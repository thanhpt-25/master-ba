"""A structured answer put back into the shape its schema asks for (spec 73 section 1).

Models other than Claude often send the right content in the wrong form: a list written as a
JSON text, one object where a list is asked for, `null` for a list that may be left out, the
whole input wrapped in one more object, or the JSON in a text block instead of the tool call.
`repair_input` undoes these slips by the schema alone; it never invents a value, so an answer
that lacks content still fails its validation and is reported as before.
"""

import json
import re
from typing import Any

_FENCE = re.compile(r"^```[A-Za-z0-9_-]*[ \t]*\n?(.*?)\n?```$", re.DOTALL)
_TRAILING_COMMA = re.compile(r",\s*([\]}])")
_CONTAINERS = frozenset({"array", "object"})


def _loads(text: str) -> Any | None:
    for candidate in (text, _TRAILING_COMMA.sub(r"\1", text)):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    return None


def parse_json_text(text: str) -> Any | None:
    """The JSON array or object a text holds, or None.

    A code fence, words before the first bracket or after the last one and commas before a
    closing bracket are tolerated.
    """
    stripped = text.strip()
    if match := _FENCE.match(stripped):
        stripped = match.group(1).strip()
    value = _loads(stripped)
    if isinstance(value, list | dict):
        return value
    starts = [i for i in (stripped.find("{"), stripped.find("[")) if i >= 0]
    if not starts:
        return None
    start = min(starts)
    end = max(stripped.rfind("}"), stripped.rfind("]"))
    if end <= start:
        return None
    value = _loads(stripped[start : end + 1])
    return value if isinstance(value, list | dict) else None


class _Schema:
    """A JSON schema with its local references resolved on the way."""

    def __init__(self, root: dict[str, Any]) -> None:
        self._defs: dict[str, Any] = root.get("$defs", {})

    def resolve(self, node: Any) -> dict[str, Any]:
        seen = 0
        while isinstance(node, dict) and isinstance(node.get("$ref"), str) and seen < 20:
            name = node["$ref"].removeprefix("#/$defs/")
            node = self._defs.get(name, {})
            seen += 1
        return node if isinstance(node, dict) else {}

    def members(self, node: Any) -> list[dict[str, Any]]:
        """The alternatives of a node: its `anyOf` / `oneOf` members, or the node itself."""
        node = self.resolve(node)
        options = node.get("anyOf") or node.get("oneOf")
        if isinstance(options, list):
            return [self.resolve(o) for o in options]
        return [node]

    def kinds(self, node: Any) -> set[str]:
        out: set[str] = set()
        for member in self.members(node):
            kind = member.get("type")
            if isinstance(kind, str):
                out.add(kind)
            elif isinstance(kind, list):
                out.update(k for k in kind if isinstance(k, str))
            elif "properties" in member:
                out.add("object")
            elif "items" in member:
                out.add("array")
            elif "enum" in member or "const" in member:
                out.add("string")
        return out

    def member(self, node: Any, kind: str) -> dict[str, Any]:
        for member in self.members(node):
            declared = member.get("type")
            if declared == kind or (isinstance(declared, list) and kind in declared):
                return member
            if kind == "object" and "properties" in member:
                return member
            if kind == "array" and "items" in member:
                return member
        return {}


def _repair(value: Any, node: Any, schema: _Schema, at: str, notes: list[str]) -> Any:
    kinds = schema.kinds(node)
    if not kinds:
        return value
    if isinstance(value, str) and kinds & _CONTAINERS and "string" not in kinds:
        parsed = parse_json_text(value)
        if parsed is not None:
            notes.append(f"{at}: JSON text read as its value")
            value = parsed
    if isinstance(value, dict) and "array" in kinds and "object" not in kinds:
        notes.append(f"{at}: one object taken as a list of one")
        value = [value]
    if isinstance(value, list) and "array" in kinds:
        items = schema.member(node, "array").get("items", {})
        return [_repair(v, items, schema, f"{at}[{i}]", notes) for i, v in enumerate(value)]
    if isinstance(value, dict) and "object" in kinds:
        return _repair_object(value, schema.member(node, "object"), schema, at, notes)
    return value


def _repair_object(
    value: dict[str, Any], node: dict[str, Any], schema: _Schema, at: str, notes: list[str]
) -> dict[str, Any]:
    properties: dict[str, Any] = node.get("properties", {})
    required = set(node.get("required", []))
    out: dict[str, Any] = {}
    for key, item in value.items():
        field = properties.get(key)
        if field is None:
            out[key] = item
            continue
        if item is None and key not in required and "null" not in schema.kinds(field):
            notes.append(f"{at}.{key}: null left out (the field has a default)")
            continue
        out[key] = _repair(item, field, schema, f"{at}.{key}", notes)
    return out


def _unwrap(value: dict[str, Any], root: dict[str, Any]) -> dict[str, Any] | None:
    """The object inside a wrapper like {"BrdDraft": {...}} or {"input": "{...}"}, or None."""
    properties = root.get("properties", {})
    if len(value) != 1:
        return None
    ((key, inner),) = value.items()
    if key in properties:
        return None
    if isinstance(inner, str):
        inner = parse_json_text(inner)
    if not isinstance(inner, dict):
        return None
    required = set(root.get("required", []))
    if required and required <= inner.keys():
        return inner
    if not required and inner.keys() & properties.keys():
        return inner
    return None


def repair_input(payload: Any, root: dict[str, Any]) -> tuple[Any, list[str]]:
    """`payload` in the shape of the tool schema `root`, and a note per repair made."""
    notes: list[str] = []
    if isinstance(payload, str):
        parsed = parse_json_text(payload)
        if isinstance(parsed, dict):
            notes.append("input: JSON text read as its value")
            payload = parsed
    if isinstance(payload, dict) and (inner := _unwrap(payload, root)) is not None:
        notes.append(f"input: unwrapped from {next(iter(payload))!r}")
        payload = inner
    return _repair(payload, root, _Schema(root), "input", notes), notes


def text_answer(blocks: list[Any]) -> dict[str, Any] | None:
    """The JSON object written in the text blocks of an answer that made no tool call."""
    text = "\n".join(
        str(getattr(b, "text", "")) for b in blocks if getattr(b, "type", None) == "text"
    )
    parsed = parse_json_text(text) if text.strip() else None
    return parsed if isinstance(parsed, dict) else None


__all__ = ["parse_json_text", "repair_input", "text_answer"]
