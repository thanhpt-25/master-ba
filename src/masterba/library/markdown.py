"""Markdown templates of a template set: read, upload, remove (spec 32 sections 3 and 5)."""

from pathlib import Path

from masterba.calibration.profile import CalibrationError
from masterba.calibration.store import valid_company
from masterba.models.enums import DocType
from masterba.rendering.md_template import (
    MAX_TEMPLATE_BYTES,
    markdown_template_path,
    parse_markdown_template,
)
from masterba.rendering.template import DEFAULT_COMPANY, template_fields_of
from masterba.trace_store.git import commit_paths, ensure_ready

SET = "set"
BUILTIN = "builtin"


def markdown_template_text(root: Path, set_id: str, doc_type: DocType) -> tuple[str, str]:
    """The template text the set uses for a type, and whether it is the set's own or built in."""
    templates = root / "templates"
    own = markdown_template_path(templates, set_id, doc_type)
    if set_id != DEFAULT_COMPANY and own.is_file():
        return own.read_text("utf-8"), SET
    default = markdown_template_path(templates, DEFAULT_COMPANY, doc_type)
    return default.read_text("utf-8"), BUILTIN


def _company_path(root: Path, set_id: str, doc_type: DocType) -> Path:
    if set_id == DEFAULT_COMPANY:
        raise CalibrationError("the built-in set cannot be changed; clone or create a set")
    valid_company(set_id)
    return markdown_template_path(root / "templates", set_id, doc_type)


def set_markdown_template(root: Path, set_id: str, doc_type: DocType, data: bytes) -> Path:
    """Validate and commit `<TYPE>.md` of a company set; nothing is written when it is refused.

    Raises `InvalidTemplateError` (every problem with its line) or `CalibrationError`.
    """
    path = _company_path(root, set_id, doc_type)
    if len(data) > MAX_TEMPLATE_BYTES:
        raise CalibrationError(f"the template is larger than {MAX_TEMPLATE_BYTES // 1000} kB")
    try:
        text = data.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError as exc:
        raise CalibrationError("the template is not UTF-8 text") from exc
    keys = [f.key for f in template_fields_of(root / "templates", set_id, doc_type)]
    parse_markdown_template(text, doc_type, f"{doc_type.value}.md", template_keys=keys)
    ensure_ready(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    commit_paths(root, [path], f"template({set_id}): markdown {doc_type.value}")
    return path


def remove_markdown_template(root: Path, set_id: str, doc_type: DocType) -> bool:
    """Delete the set's own template so the built-in one is used; False when it had none."""
    path = _company_path(root, set_id, doc_type)
    if not path.is_file():
        return False
    ensure_ready(root)
    path.unlink()
    commit_paths(root, [path], f"template({set_id}): remove markdown {doc_type.value}")
    return True
