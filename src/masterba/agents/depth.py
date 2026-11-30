"""Depth gate of the design stages (spec 33 section 2). No LLM.

Checks that each design item fills the headings a Japanese SIer reviewer expects for its kind.
A heading may say that its content is open (未定): the gate checks that it was considered, not
that the input decided it.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from masterba.models.enums import FacetKey
from masterba.models.payloads import FACET_LABELS, ItemFacet, ItemField

F = FacetKey


@dataclass(frozen=True)
class Depth:
    """What a kind must contain: facets, the least steps of `processing`, item fields."""

    facets: tuple[FacetKey, ...]
    min_steps: int = 0
    min_fields: int = 0
    typed_fields: bool = False  # every item field needs a data_type (a table column)


DEPTH_BY_KIND: dict[str, Depth] = {
    "function": Depth((F.PROCESSING, F.INPUT, F.OUTPUT, F.ERRORS), min_steps=2),
    "screen": Depth((F.EVENTS, F.VALIDATION, F.ERRORS), min_fields=1),
    "interface": Depth((F.EXCHANGE, F.ERRORS), min_fields=1),
    "data_entity": Depth((F.DATA_LIFECYCLE,), min_fields=1),
    "module": Depth((F.OPERATIONS, F.ERRORS)),
    "processing_step": Depth((F.PROCESSING, F.ERRORS), min_steps=3),
    "db_table": Depth((F.DATA_LIFECYCLE,), min_fields=1, typed_fields=True),
    "api": Depth((F.EXCHANGE, F.ERRORS), min_fields=1),
}


class DeepItem(Protocol):
    @property
    def kind(self) -> Enum: ...
    @property
    def facets(self) -> list[ItemFacet]: ...
    @property
    def data_fields(self) -> list[ItemField]: ...


def steps(body: str) -> int:
    """The non-empty lines of a facet body."""
    return sum(1 for line in body.splitlines() if line.strip())


def _facet_name(key: FacetKey) -> str:
    return f"{key.value} ({FACET_LABELS[key]})"


def validate_depth(items: Sequence[DeepItem]) -> list[str]:
    """Gate errors for items that miss a required facet or item field of their kind.

    Facets and fields get no language check: a column name, an endpoint or a status code is
    rightly written in ASCII inside a Japanese document; the description is checked instead.
    """
    errors: list[str] = []
    for index, item in enumerate(items, start=1):
        kind = str(item.kind.value)
        where = f"item {index} ({kind})"
        by_key: dict[FacetKey, ItemFacet] = {}
        for facet in item.facets:
            if facet.key in by_key:
                errors.append(f"{where}: facet {_facet_name(facet.key)} appears twice; merge them")
            by_key.setdefault(facet.key, facet)
        depth = DEPTH_BY_KIND.get(kind)
        if depth is None:
            continue
        for key in depth.facets:
            found = by_key.get(key)
            if found is None or not found.body.strip():
                errors.append(
                    f"{where}: facet {_facet_name(key)} is missing; write it, or state that it "
                    "is open (未定) and why"
                )
            elif key is F.PROCESSING and steps(found.body) < depth.min_steps:
                errors.append(
                    f"{where}: facet {_facet_name(key)} has {steps(found.body)} step(s); write "
                    f"at least {depth.min_steps} numbered steps, one per line, in order"
                )
        if len(item.data_fields) < depth.min_fields:
            errors.append(
                f"{where}: no item fields (data_fields); list every "
                f"{'column' if depth.typed_fields else 'input, display and output item'} "
                "with its type, length, whether it is required and its rule"
            )
        if depth.typed_fields:
            untyped = [f.name for f in item.data_fields if not f.data_type.strip()]
            if untyped:
                errors.append(f"{where}: fields without data_type: {', '.join(untyped)}")
    return errors


def depth_view(item: DeepItem, indent: str = "    ") -> list[str]:
    """Facets and item fields as extra lines under an item of a design view."""
    lines: list[str] = []
    for facet in item.facets:
        body = facet.body.strip().splitlines()
        lines.append(f"{indent}{facet.key.value}: {body[0] if body else ''}")
        lines.extend(f"{indent}  {line}" for line in body[1:] if line.strip())
    for field in item.data_fields:
        required = {True: "required", False: "optional", None: ""}[field.required]
        parts = [field.role, field.data_type, field.length, required, field.rule]
        lines.append(f"{indent}field {field.name}: " + " | ".join(p for p in parts if p))
    return lines
