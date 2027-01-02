"""Typed form of `TemplateDefinition.cell_bindings` / `validation_rules` (spec 02 section 2).

`TemplateDefinition` keeps plain dicts (spec 01); these models are parsed from them when a
template is loaded, so a malformed template fails there and not in the middle of a render.
"""

from collections.abc import Callable, Iterable
from typing import Annotated, Any, Literal, cast, get_args

from pydantic import (
    Field,
    SerializerFunctionWrapHandler,
    TypeAdapter,
    field_validator,
    model_serializer,
)

from masterba.models import (
    PAYLOAD_BY_TYPE,
    BasicDesignContent,
    DetailDesignContent,
    Document,
    PayloadItem,
    TestSpecContent,
)
from masterba.models.base import FrozenModel
from masterba.models.enums import DocType, SectionKey
from masterba.models.payloads import SECTIONS_BY_TYPE, TestExclusion
from masterba.rendering.context import (
    CLASSIFICATION,
    DOC_TITLES,
    FIELD_ROW_FIELDS,
    PUBLISHER,
    QUESTION_FIELDS,
    REVISION_FIELDS,
    TRACE_FIELDS,
    RenderContext,
    version_label,
)
from masterba.rendering.errors import InvalidTemplateError

EXCEL_MAX_CELL_LENGTH = 32767


def _this_revision(d: Document, c: RenderContext, attr: str) -> str | None:
    revision = c.revision(d.version)
    return getattr(revision, attr) if revision else None


HEADER_SOURCES: dict[str, Callable[[Document, RenderContext], str | int | None]] = {
    "$document.id": lambda d, c: d.id,
    "$document.type": lambda d, c: d.type.value,
    "$document.title": lambda d, c: DOC_TITLES[d.type],
    "$document.version": lambda d, c: d.version,
    "$document.version_label": lambda d, c: version_label(d.version),
    "$document.classification": lambda d, c: CLASSIFICATION,
    "$document.publisher": lambda d, c: PUBLISHER,
    "$document.status": lambda d, c: d.status.value,
    "$document.template_id": lambda d, c: d.template_id,
    "$document.author": lambda d, c: c.author or None,
    "$document.created_on": lambda d, c: c.created_on,
    "$document.updated_on": lambda d, c: _this_revision(d, c, "date"),
    "$document.approver": lambda d, c: _this_revision(d, c, "approver"),
    "$document.approved_on": lambda d, c: _this_revision(d, c, "approved_on"),
    "$project.id": lambda d, c: d.project_id,
    "$project.name": lambda d, c: d.project_id,
    "$project.company": lambda d, c: c.company,
}

ListSource = Literal["$revisions", "$trace", "$exclusions", "$questions", "$fields"]
LIST_FIELDS: dict[str, frozenset[str]] = {
    "$revisions": REVISION_FIELDS,
    "$trace": TRACE_FIELDS,
    "$exclusions": frozenset(TestExclusion.model_fields),
    "$questions": QUESTION_FIELDS,
    "$fields": FIELD_ROW_FIELDS,
}
# Derived item fields a table column may bind (spec 27 section 2, spec 33 section 6).
CODE_FIELD = "$code"
VERIFIES_NAME_FIELD = "$verifies_name"
DETAILS_FIELD = "$details"
# Spec 59: a column or a Markdown row field `template:<key>` prints a template field's value.
TEMPLATE_PREFIX = "template:"


def template_key(name: str) -> str | None:
    """The key of a `template:<key>` field name, else None."""
    return name.removeprefix(TEMPLATE_PREFIX) if name.startswith(TEMPLATE_PREFIX) else None


def template_names(keys: Iterable[str]) -> frozenset[str]:
    return frozenset(f"{TEMPLATE_PREFIX}{k}" for k in keys)


def is_design(doc_type: DocType) -> bool:
    """Basic and Detail Design carry facets and item fields (spec 33)."""
    return PAYLOAD_BY_TYPE[doc_type] in (BasicDesignContent, DetailDesignContent)


def list_sources(doc_type: DocType) -> dict[str, frozenset[str]]:
    """The list sources a template of this type may use, with their fields."""
    sources = dict(LIST_FIELDS)
    if PAYLOAD_BY_TYPE[doc_type] is not TestSpecContent:
        sources.pop("$exclusions")
    if not is_design(doc_type):
        sources.pop("$fields")
    return sources


def derived_fields(doc_type: DocType) -> frozenset[str]:
    """Derived item fields a column over this type's items may bind."""
    known = {CODE_FIELD}
    if PAYLOAD_BY_TYPE[doc_type] is TestSpecContent:
        known.add(VERIFIES_NAME_FIELD)
    if is_design(doc_type):
        known.add(DETAILS_FIELD)
    return frozenset(known)


_CELL = r"^[A-Z]{1,3}[1-9][0-9]*$"
_COLUMN = r"^[A-Z]{1,3}$"


class HeaderBinding(FrozenModel):
    sheet: str = Field(min_length=1)
    cell: str = Field(pattern=_CELL)
    source: str
    value_map: str | None = None

    @field_validator("source")
    @classmethod
    def _known_source(cls, value: str) -> str:
        if value not in HEADER_SOURCES:
            raise ValueError(f"unknown header source {value}; allowed: {sorted(HEADER_SOURCES)}")
        return value


class NumberingBinding(FrozenModel):
    column: str = Field(pattern=_COLUMN)


class ColumnBinding(FrozenModel):
    col: str = Field(pattern=_COLUMN)
    field: str | None = None
    value_map: str | None = None


class TableBinding(FrozenModel):
    sheet: str = Field(min_length=1)
    start_row: int = Field(ge=1)
    items: Literal["$content.items"] = "$content.items"
    where: dict[str, str] = Field(default_factory=dict)
    numbering: NumberingBinding | None = None
    columns: list[ColumnBinding] = Field(min_length=1)


class ListBinding(FrozenModel):
    """A table filled from the render context or the exclusions, not from `content.items`."""

    sheet: str = Field(min_length=1)
    start_row: int = Field(ge=1)
    source: ListSource
    numbering: NumberingBinding | None = None
    columns: list[ColumnBinding] = Field(min_length=1)


class SectionBinding(FrozenModel):
    """A prose section of the payload: its body in one cell, its sources in another."""

    sheet: str = Field(min_length=1)
    key: SectionKey
    body_cell: str = Field(pattern=_CELL)
    sources_cell: str | None = Field(default=None, pattern=_CELL)
    empty_text: str | None = None


class ItemCell(FrozenModel):
    """One cell of an item's own sheet (spec 61 section 6)."""

    cell: str = Field(pattern=_CELL)
    field: str
    value_map: str | None = None


class ItemFieldsTable(FrozenModel):
    """The item's 項目定義 rows on its own sheet; columns name `$fields` fields."""

    start_row: int = Field(ge=1)
    numbering: NumberingBinding | None = None
    columns: list[ColumnBinding] = Field(min_length=1)


class ItemSheetBinding(FrozenModel):
    """A pattern sheet copied once per matching item, named by `title` (spec 61 section 6)."""

    sheet: str = Field(min_length=1)
    where: dict[str, str] = Field(default_factory=dict)
    title: str = CODE_FIELD
    cells: list[ItemCell] = Field(default_factory=list)
    fields: ItemFieldsTable | None = None


class Bindings(FrozenModel):
    header: list[HeaderBinding] = Field(default_factory=list)
    tables: list[TableBinding] = Field(default_factory=list)
    lists: list[ListBinding] = Field(default_factory=list)
    sections: list[SectionBinding] = Field(default_factory=list)
    value_maps: dict[str, dict[str, str]] = Field(default_factory=dict)
    # Spec 61: left out of the JSON while empty, so existing definitions stay the same bytes.
    item_sheets: list[ItemSheetBinding] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _omit_empty(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if not self.item_sheets:
            data.pop("item_sheets", None)
        return data


class MaxCellLength(FrozenModel):
    rule: Literal["max_cell_length"]
    limit: int = Field(ge=1, le=EXCEL_MAX_CELL_LENGTH)


class NonEmptyTable(FrozenModel):
    rule: Literal["non_empty_table"]
    table: str = Field(min_length=1)


Rule = Annotated[MaxCellLength | NonEmptyTable, Field(discriminator="rule")]
RULES_ADAPTER: TypeAdapter[list[Rule]] = TypeAdapter(list[Rule])


def item_class(doc_type: DocType) -> type[PayloadItem]:
    annotation = PAYLOAD_BY_TYPE[doc_type].model_fields["items"].annotation
    (cls,) = get_args(annotation)
    return cast(type[PayloadItem], cls)


def validate_bindings(
    bindings: Bindings,
    doc_type: DocType,
    sheet_map: dict[str, str],
    template_keys: Iterable[str] = (),
) -> None:
    """Fail with `InvalidTemplateError` unless every reference resolves.

    `template_keys` are the set's template fields (spec 59); a column may bind `template:<key>`.
    """
    fields = set(item_class(doc_type).model_fields) - {"template_fields"}
    problems: list[str] = []
    for head in bindings.header:
        if head.sheet not in sheet_map:
            problems.append(f"header sheet {head.sheet!r} is not in sheet_map")
        if head.value_map is not None and head.value_map not in bindings.value_maps:
            problems.append(f"value_map {head.value_map!r} is not defined")
    for table in bindings.tables:
        for key in table.where:
            if key not in fields:
                problems.append(f"where field {key!r} is not a {doc_type.value} item field")
        known = fields | derived_fields(doc_type) | template_names(template_keys)
        problems += _check_columns(table, bindings, known, f"a {doc_type.value} item field")
    allowed_lists = list_sources(doc_type)
    for listed in bindings.lists:
        if listed.source not in allowed_lists:
            what = "exclusions" if listed.source == "$exclusions" else "item fields ($fields)"
            problems.append(f"{doc_type.value} has no {what}")
        known = set(LIST_FIELDS[listed.source])
        problems += _check_columns(listed, bindings, known, f"a {listed.source} field")
    for section in bindings.sections:
        if section.key not in SECTIONS_BY_TYPE.get(doc_type, ()):
            problems.append(f"{doc_type.value} has no section {section.key.value!r}")
    sheets = {t.sheet for t in bindings.tables} | {t.sheet for t in bindings.lists}
    sheets |= {s.sheet for s in bindings.sections}
    for name in sorted(sheets - set(sheet_map)):
        problems.append(f"table sheet {name!r} is not in sheet_map")
    problems += _check_stacked(bindings)
    known = fields | derived_fields(doc_type) | template_names(template_keys)
    problems += _check_item_sheets(bindings, doc_type, sheet_map, known)
    if problems:
        raise InvalidTemplateError("; ".join(problems))


def _check_columns(
    table: TableBinding | ListBinding, bindings: Bindings, known: set[str], what: str
) -> list[str]:
    problems: list[str] = []
    used = [c.col for c in table.columns]
    if table.numbering is not None:
        used.append(table.numbering.column)
    if len(used) != len(set(used)):
        problems.append(f"table {table.sheet!r} binds one column twice")
    for column in table.columns:
        if column.field is not None and column.field not in known:
            problems.append(f"field {column.field!r} is not {what}")
        if column.value_map is not None and column.value_map not in bindings.value_maps:
            problems.append(f"value_map {column.value_map!r} is not defined")
    return problems


def _check_stacked(bindings: Bindings) -> list[str]:
    """Tables and lists of one sheet start on different rows (spec 61 section 5)."""
    starts: dict[tuple[str, int], int] = {}
    tables: list[TableBinding | ListBinding] = [*bindings.tables, *bindings.lists]
    for table in tables:
        key = (table.sheet, table.start_row)
        starts[key] = starts.get(key, 0) + 1
    return [
        f"two tables of sheet {sheet!r} start on row {row}"
        for (sheet, row), count in sorted(starts.items())
        if count > 1
    ]


def _check_item_sheets(
    bindings: Bindings, doc_type: DocType, sheet_map: dict[str, str], known: set[str]
) -> list[str]:
    problems: list[str] = []
    used = {t.sheet for t in bindings.tables} | {t.sheet for t in bindings.lists}
    used |= {s.sheet for s in bindings.sections} | {h.sheet for h in bindings.header}
    seen: set[str] = set()
    for item_sheet in bindings.item_sheets:
        where = f"item sheet {item_sheet.sheet!r}"
        if item_sheet.sheet not in sheet_map:
            problems.append(f"{where} is not in sheet_map")
        if item_sheet.sheet in used or item_sheet.sheet in seen:
            problems.append(f"{where} is already used by another binding")
        seen.add(item_sheet.sheet)
        for key in item_sheet.where:
            if key not in known:
                problems.append(f"{where}: where field {key!r} is not an item field")
        if item_sheet.title not in known:
            problems.append(f"{where}: title field {item_sheet.title!r} is not an item field")
        for cell in item_sheet.cells:
            if cell.field not in known:
                problems.append(f"{where}: field {cell.field!r} is not a {doc_type.value} field")
            if cell.value_map is not None and cell.value_map not in bindings.value_maps:
                problems.append(f"{where}: value_map {cell.value_map!r} is not defined")
        table = item_sheet.fields
        if table is None:
            continue
        if not is_design(doc_type):
            problems.append(f"{where}: {doc_type.value} has no item fields ($fields)")
        listed = ListBinding(
            sheet=item_sheet.sheet,
            start_row=table.start_row,
            source="$fields",
            numbering=table.numbering,
            columns=table.columns,
        )
        problems += _check_columns(listed, bindings, set(LIST_FIELDS["$fields"]), "a $fields field")
    return problems
