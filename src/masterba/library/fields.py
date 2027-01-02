"""Template fields of a set: adopt from a placeholder report, add, remove, bind (spec 59 s. 3).

A set's template fields live in its `<TYPE>.template.json`. Every change is checked with the
renderer's own loader before it is written, removes the confirmation of a calibrated template
(the person confirms the changed template again) and is one commit.
"""

import json
from pathlib import Path

from pydantic import ValidationError

from masterba.calibration import store as calibration
from masterba.calibration.placeholders.models import PlaceholderKind, PlaceholderReport
from masterba.calibration.profile import CalibrationError
from masterba.models import TemplateDefinition, TemplateField
from masterba.models.enums import DocType
from masterba.rendering import InvalidTemplateError
from masterba.rendering.bindings import (
    TEMPLATE_PREFIX,
    Bindings,
    ColumnBinding,
    item_class,
    validate_bindings,
)
from masterba.rendering.md_template import load_markdown_template, markdown_template_path
from masterba.rendering.template import DEFAULT_COMPANY, template_fields_of
from masterba.trace_store.git import commit_paths, ensure_ready


def list_fields(root: Path, set_id: str, doc_type: DocType) -> list[TemplateField]:
    """The template fields a project of this set renders with (the built-in set has none)."""
    return list(template_fields_of(root / "templates", set_id, doc_type))


def _definition(root: Path, set_id: str, doc_type: DocType) -> tuple[Path, TemplateDefinition]:
    if set_id == DEFAULT_COMPANY:
        raise CalibrationError("the built-in set cannot be changed; clone or create a set")
    paths = calibration.paths_for(root, set_id, doc_type)
    if not paths.definition.is_file():
        raise CalibrationError(f"{set_id} has no template of {doc_type.value}")
    try:
        data = json.loads(paths.definition.read_text("utf-8"))
        return paths.definition, TemplateDefinition.model_validate(data)
    except (OSError, ValueError) as exc:
        raise CalibrationError(f"{paths.definition.name}: {exc}") from exc


def _save(
    root: Path, set_id: str, doc_type: DocType, definition: TemplateDefinition, action: str
) -> Path:
    """Check with the renderer's rules, write, drop the confirmation, commit."""
    try:
        bindings = Bindings.model_validate(definition.cell_bindings)
        sheet_map = {str(k): str(v) for k, v in definition.sheet_map.items()}
        keys = [f.key for f in definition.template_fields]
        validate_bindings(bindings, doc_type, sheet_map, keys)
    except (ValidationError, InvalidTemplateError) as exc:
        raise CalibrationError(f"the changed template would not load: {exc}") from exc
    paths = calibration.paths_for(root, set_id, doc_type)
    ensure_ready(root)
    calibration.write_definition(paths.definition, definition)
    files = [paths.definition]
    if paths.confirmed.exists():
        paths.confirmed.unlink()
        files.append(paths.confirmed)
    commit_paths(root, files, f"template({set_id}): {action} {doc_type.value}")
    return paths.definition


def _with_fields(definition: TemplateDefinition, fields: list[TemplateField]) -> TemplateDefinition:
    try:
        return TemplateDefinition.model_validate(
            {**definition.model_dump(mode="json"), "template_fields": fields}
        )
    except ValidationError as exc:
        raise CalibrationError(str(exc)) from exc


def _check_new(definition: TemplateDefinition, doc_type: DocType, field: TemplateField) -> None:
    if field.key in {f.key for f in definition.template_fields}:
        raise CalibrationError(f"the set already has a template field {field.key}")
    if field.key in item_class(doc_type).model_fields:
        raise CalibrationError(f"{field.key} is an item field of {doc_type.value}")


def add_field(root: Path, set_id: str, doc_type: DocType, field: TemplateField) -> Path:
    """Add one template field to the set's template of this type."""
    _, definition = _definition(root, set_id, doc_type)
    _check_new(definition, doc_type, field)
    changed = _with_fields(definition, [*definition.template_fields, field])
    return _save(root, set_id, doc_type, changed, f"add field {field.key} to")


def fields_from_report(report: PlaceholderReport) -> list[TemplateField]:
    """The `new_content` classes of a placeholder report as template fields (spec 59 s. 3.2).

    A `choice` without choices (the report does not list them) becomes `text`; the person
    adds the choices with `template fields add` when the template names them.
    """
    labels = {c.id: c.label for c in report.candidates}
    fields: list[TemplateField] = []
    for cls in report.classes:
        if cls.kind is not PlaceholderKind.NEW_CONTENT or not cls.proposed_key:
            continue
        kind = cls.value_type if cls.value_type in {"text", "date", "number"} else "text"
        label = (labels.get(cls.candidate) or cls.proposed_key).strip()[:80] or cls.proposed_key
        fields.append(
            TemplateField(
                key=cls.proposed_key,
                label=label,
                value_type=kind,
                required=bool(cls.required),
                hint=cls.reason[:200],
            )
        )
    return fields


def adopt_report(
    root: Path, set_id: str, report_path: Path, keys: list[str] | None = None
) -> tuple[Path, list[TemplateField]]:
    """Add the report's new-content fields (all, or `keys`) to the set's template of its type."""
    try:
        report = PlaceholderReport.model_validate_json(report_path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise CalibrationError(f"{report_path.name} is not a placeholder report: {exc}") from exc
    offered = fields_from_report(report)
    if keys is not None:
        unknown = sorted(set(keys) - {f.key for f in offered})
        if unknown:
            raise CalibrationError(f"the report proposes no new-content field {unknown}")
        offered = [f for f in offered if f.key in keys]
    if not offered:
        raise CalibrationError("the report proposes no new-content field")
    _, definition = _definition(root, set_id, report.doc_type)
    for field in offered:
        _check_new(definition, report.doc_type, field)
    changed = _with_fields(definition, [*definition.template_fields, *offered])
    path = _save(root, set_id, report.doc_type, changed, f"add {len(offered)} field(s) to")
    return path, offered


def _uses(root: Path, set_id: str, doc_type: DocType, definition: TemplateDefinition) -> set[str]:
    """The template field keys the set's Excel and Markdown templates print."""
    used: set[str] = set()
    bindings = Bindings.model_validate(definition.cell_bindings)
    for table in bindings.tables:
        used |= {
            c.field.removeprefix(TEMPLATE_PREFIX)
            for c in table.columns
            if c.field and c.field.startswith(TEMPLATE_PREFIX)
        }
    markdown = markdown_template_path(root / "templates", set_id, doc_type)
    if markdown.is_file():
        keys = [f.key for f in definition.template_fields]
        template = load_markdown_template(markdown, doc_type, keys)
        used |= {
            kind.removeprefix(f"field:{TEMPLATE_PREFIX}")
            for kind in template.data_kinds()
            if kind.startswith(f"field:{TEMPLATE_PREFIX}")
        }
    return used


def remove_field(root: Path, set_id: str, doc_type: DocType, key: str) -> Path:
    """Remove a template field that no Excel column and no Markdown row prints."""
    _, definition = _definition(root, set_id, doc_type)
    if key not in {f.key for f in definition.template_fields}:
        raise CalibrationError(f"the set has no template field {key}")
    if key in _uses(root, set_id, doc_type, definition):
        raise CalibrationError(f"{key} is still printed by the set's templates; unbind it first")
    kept = [f for f in definition.template_fields if f.key != key]
    return _save(root, set_id, doc_type, _with_fields(definition, kept), f"remove field {key} of")


def bind_field(root: Path, set_id: str, doc_type: DocType, sheet: str, col: str, key: str) -> Path:
    """Print a template field in column `col` of the item table on `sheet`.

    A calibrated template whose sample is on this server is changed through its mapping draft
    (spec 09 `template set`), so the draft and the definition stay one; any other set's
    definition (a clone, a built set) is changed directly.
    """
    path, definition = _definition(root, set_id, doc_type)
    if key not in {f.key for f in definition.template_fields}:
        raise CalibrationError(f"the set has no template field {key}")
    name = f"{TEMPLATE_PREFIX}{key}"
    paths = calibration.paths_for(root, set_id, doc_type)
    if paths.calibration.is_file() and paths.sample.is_file():
        calibration.set_column(root, set_id, doc_type, sheet, col, name)
        return path
    bindings = Bindings.model_validate(definition.cell_bindings)
    sheet_map = {str(k): str(v) for k, v in definition.sheet_map.items()}
    table = next((t for t in bindings.tables if sheet in {t.sheet, sheet_map.get(t.sheet)}), None)
    if table is None:
        raise CalibrationError(f"the template has no item table on sheet {sheet!r}")
    if table.numbering is not None and table.numbering.column == col:
        raise CalibrationError(f"column {col} holds the row number")
    columns = [c for c in table.columns if c.col != col]
    columns.append(ColumnBinding(col=col, field=name))
    columns.sort(key=lambda c: (len(c.col), c.col))
    changed = bindings.model_copy(
        update={
            "tables": [
                t.model_copy(update={"columns": columns}) if t is table else t
                for t in bindings.tables
            ]
        }
    )
    data = definition.model_dump(mode="json")
    data["cell_bindings"] = changed.model_dump(mode="json")
    updated = TemplateDefinition.model_validate(data)
    return _save(root, set_id, doc_type, updated, f"bind field {key} in")
