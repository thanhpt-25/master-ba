"""What a template set prints compared with the built-in set (spec 29 section 2, spec 32)."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from masterba.models.enums import DocType
from masterba.rendering.bindings import Bindings
from masterba.rendering.md_template import MarkdownTemplate, resolve_markdown_template
from masterba.rendering.template import DEFAULT_COMPANY, resolve_template


@dataclass(frozen=True)
class CoverageRow:
    kind: str
    printed: bool

    def to_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "printed": self.printed}


@dataclass(frozen=True)
class TypeCoverage:
    doc_type: DocType
    state: str  # "calibrated" / "custom" (Markdown) or "fallback" (the built-in one is used)
    rows: tuple[CoverageRow, ...]

    @property
    def dropped(self) -> list[str]:
        return [r.kind for r in self.rows if not r.printed]

    def to_json(self) -> dict[str, Any]:
        return {
            "doc_type": self.doc_type.value,
            "state": self.state,
            "rows": [r.to_json() for r in self.rows],
            "dropped": self.dropped,
        }


@dataclass(frozen=True)
class Coverage:
    set_id: str
    types: tuple[TypeCoverage, ...]
    markdown: tuple[TypeCoverage, ...] = ()  # the Markdown templates (spec 32 section 4)

    @property
    def gaps(self) -> int:
        return sum(len(t.dropped) for t in (*self.types, *self.markdown))

    def to_json(self) -> dict[str, Any]:
        return {
            "set": self.set_id,
            "gaps": self.gaps,
            "types": [t.to_json() for t in self.types],
            "markdown": [t.to_json() for t in self.markdown],
        }


# Header sources that print the same value.
SAME_VALUE = {"$document.version_label": "$document.version", "$project.name": "$project.id"}


def kinds(bindings: Bindings) -> list[str]:
    """The data kinds a template prints, in a stable order."""
    found = [f"header:{SAME_VALUE.get(h.source, h.source)}" for h in bindings.header]
    for table in bindings.tables:
        found += [f"field:{c.field}" for c in table.columns if c.field]
    found += [f"list:{listed.source}" for listed in bindings.lists]
    found += [f"section:{s.key.value}" for s in bindings.sections]
    for item_sheet in bindings.item_sheets:  # spec 61 section 6
        found += [f"field:{c.field}" for c in item_sheet.cells]
        if item_sheet.fields is not None:
            found.append("list:$fields")
    return list(dict.fromkeys(found))


def type_coverage(templates_root: Path, set_id: str, doc_type: DocType) -> TypeCoverage:
    builtin = resolve_template(templates_root, DEFAULT_COMPANY, doc_type)
    used = resolve_template(templates_root, set_id, doc_type)
    expected = kinds(builtin.bindings)
    if used.shell_path == builtin.shell_path:
        return TypeCoverage(doc_type, "fallback", tuple(CoverageRow(k, True) for k in expected))
    printed = set(kinds(used.bindings))
    rows = tuple(CoverageRow(k, k in printed) for k in expected)
    return TypeCoverage(doc_type, "calibrated", rows)


def markdown_kinds(template: MarkdownTemplate) -> list[str]:
    return list(dict.fromkeys(_same(k) for k in template.data_kinds()))


def _same(kind: str) -> str:
    head, _, source = kind.partition(":")
    return f"header:{SAME_VALUE.get(source, source)}" if head == "header" else kind


def markdown_coverage(templates_root: Path, set_id: str, doc_type: DocType) -> TypeCoverage:
    """The set's Markdown template against the built-in one (spec 32 section 4)."""
    builtin = resolve_markdown_template(templates_root, DEFAULT_COMPANY, doc_type)
    used = resolve_markdown_template(templates_root, set_id, doc_type)
    expected = markdown_kinds(builtin)
    if used.path == builtin.path:
        return TypeCoverage(doc_type, "fallback", tuple(CoverageRow(k, True) for k in expected))
    printed = set(markdown_kinds(used))
    return TypeCoverage(doc_type, "custom", tuple(CoverageRow(k, k in printed) for k in expected))


def coverage(templates_root: Path, set_id: str, doc_types: list[DocType]) -> Coverage:
    return Coverage(
        set_id,
        tuple(type_coverage(templates_root, set_id, t) for t in doc_types),
        tuple(markdown_coverage(templates_root, set_id, t) for t in doc_types),
    )
