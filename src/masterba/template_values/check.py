"""Deterministic checks of template field values (spec 59 section 4.3). No model, no I/O."""

import datetime as dt
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from masterba.models import TemplateField
from masterba.models.enums import ItemStatus
from masterba.models.payloads import TEMPLATE_VALUE_MAX, Payload, PayloadItem, payload_items

_NUMBER = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
MAX_TEXT_LINES = 20


@dataclass(frozen=True)
class Gap:
    """A required template field an active item has no value for."""

    item: str
    key: str


def check_values(field: TemplateField, value: str) -> str | None:
    """Why `value` is not a value of `field`, or None when it is."""
    text = value.strip()
    if not text:
        return "the value is empty"
    if len(text) > TEMPLATE_VALUE_MAX:
        return f"the value is longer than {TEMPLATE_VALUE_MAX} characters"
    if field.value_type == "date":
        try:
            dt.date.fromisoformat(text)
        except ValueError:
            return "a date is written YYYY-MM-DD"
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return "a date is written YYYY-MM-DD"
    if field.value_type == "number" and not _NUMBER.match(text.replace(",", "")):
        return "a number is digits with an optional sign and decimal point"
    if field.value_type == "choice" and text not in field.choices:
        return f"the value must be one of {', '.join(field.choices)}"
    if field.value_type == "text" and text.count("\n") >= MAX_TEXT_LINES:
        return f"a text value has fewer than {MAX_TEXT_LINES} lines"
    return None


def active_items(content: Payload) -> list[PayloadItem]:
    return [i for i in payload_items(content) if i.status is ItemStatus.ACTIVE]


def missing_values(content: Payload, fields: Sequence[TemplateField]) -> list[Gap]:
    """Required fields with no valid value on an active item, in item then field order."""
    gaps: list[Gap] = []
    for item in active_items(content):
        for field in fields:
            value = item.template_fields.get(field.key)
            if field.required and (value is None or check_values(field, value) is not None):
                gaps.append(Gap(item.item_id, field.key))
    return gaps


def unknown_keys(content: Payload, fields: Iterable[TemplateField]) -> list[Gap]:
    """Values kept for keys the set no longer has (after a field was removed or renamed)."""
    keys = {f.key for f in fields}
    return [
        Gap(item.item_id, key)
        for item in payload_items(content)
        for key in item.template_fields
        if key not in keys
    ]
