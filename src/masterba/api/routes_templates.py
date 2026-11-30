"""Company templates: upload a sample, review, confirm (spec 09 section 7).

Access follows the template library (spec 29 section 6.1): reading needs the set to be
visible, a new set needs approver or above and belongs to its uploader, everything else needs
the owner of the set or an admin.
"""

import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from masterba import calibration, library
from masterba.api.auth import RANK
from masterba.api.deps import audit, state_of
from masterba.api.roles import Me
from masterba.api.routes_library import managed_set, visible_set
from masterba.api.schemas import SetColumnBody
from masterba.calibration.profile import MAX_BYTES
from masterba.calibration.store import paths_for
from masterba.models.enums import DocType
from masterba.rendering.errors import InvalidTemplateError
from masterba.rendering.md_template import MAX_TEMPLATE_BYTES

router = APIRouter(prefix="/api/templates")


def _doc_type(value: str) -> DocType:
    try:
        return DocType(value)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="no such document type") from exc


def _summary(root: Path, company: str, doc_type: DocType) -> dict[str, Any]:
    draft = calibration.load_draft(root, company, doc_type)
    return {
        "company": company,
        "doc_type": doc_type.value,
        "state": calibration.state_of(root, company, doc_type),
        "mapping": draft.model_dump(mode="json"),
        "problems": calibration.check(root, company, doc_type),
    }


@router.get("")
def list_templates(request: Request, user: Me) -> list[dict[str, str]]:
    app = state_of(request)
    rows = calibration.list_templates(app.settings.root)
    return [r for r in rows if app.templates.sees(r["company"], user)]


@router.post("/{company}/{doc_type}/calibrate", status_code=201)
async def calibrate(
    request: Request,
    company: str,
    doc_type: str,
    file: UploadFile,
    user: Me,
    replace: bool = False,
) -> dict[str, Any]:
    kind = _doc_type(doc_type)
    app = state_of(request)
    root = app.settings.root
    if RANK[user.role] < RANK["approver"]:
        raise HTTPException(status_code=403, detail="your role may not do this")
    new_set = company not in app.templates.existing()
    if not new_set:
        managed_set(app, company, user)
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(status_code=400, detail="the sample is larger than 5 MB")
    suffix = Path(file.filename or "").suffix.lower()
    if suffix != ".xlsx":
        raise HTTPException(status_code=400, detail="upload an .xlsx workbook")
    with tempfile.TemporaryDirectory() as scratch:
        sample = Path(scratch) / "sample.xlsx"
        sample.write_bytes(raw)
        result = calibration.calibrate(root, company, kind, sample, replace=replace)
    if new_set:
        app.templates.create(company, user.name)
    return {**_summary(root, company, kind), "messages": list(result.messages)}


@router.get("/{company}/{doc_type}")
def read_template(request: Request, company: str, doc_type: str, user: Me) -> dict[str, Any]:
    app = state_of(request)
    visible_set(app, company, user)
    return _summary(app.settings.root, company, _doc_type(doc_type))


@router.put("/{company}/{doc_type}/mapping")
def set_column(
    request: Request, company: str, doc_type: str, body: SetColumnBody, user: Me
) -> dict[str, Any]:
    managed_set(state_of(request), company, user)
    root = state_of(request).settings.root
    kind = _doc_type(doc_type)
    calibration.set_column(root, company, kind, body.sheet, body.col, body.field)
    return _summary(root, company, kind)


@router.post("/{company}/{doc_type}/preview")
def preview(request: Request, company: str, doc_type: str, user: Me) -> dict[str, Any]:
    managed_set(state_of(request), company, user)
    shown = calibration.preview(state_of(request).settings.root, company, _doc_type(doc_type))
    return {"differences": list(shown.differences)}


@router.get("/{company}/{doc_type}/preview.xlsx")
def preview_file(request: Request, company: str, doc_type: str, user: Me) -> FileResponse:
    managed_set(state_of(request), company, user)
    kind = _doc_type(doc_type)
    root = state_of(request).settings.root
    path = paths_for(root, company, kind).preview
    if not path.exists():
        raise HTTPException(status_code=404, detail="render a preview first")
    return FileResponse(
        path,
        filename=path.name,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@router.post("/{company}/{doc_type}/confirm")
def confirm(request: Request, company: str, doc_type: str, user: Me) -> dict[str, Any]:
    managed_set(state_of(request), company, user)
    root = state_of(request).settings.root
    kind = _doc_type(doc_type)
    calibration.confirm(root, company, kind, user.name)
    return _summary(root, company, kind)


@router.post("/{company}/{doc_type}/unconfirm")
def unconfirm(request: Request, company: str, doc_type: str, user: Me) -> dict[str, Any]:
    managed_set(state_of(request), company, user)
    root = state_of(request).settings.root
    kind = _doc_type(doc_type)
    calibration.unconfirm(root, company, kind)
    return _summary(root, company, kind)


# -- Markdown templates (spec 32 section 5) ---------------------------------------------


def _markdown(root: Path, company: str, kind: DocType) -> dict[str, Any]:
    text, source = library.markdown_template_text(root, company, kind)
    return {"company": company, "doc_type": kind.value, "source": source, "text": text}


@router.get("/{company}/{doc_type}/markdown")
def read_markdown(request: Request, company: str, doc_type: str, user: Me) -> dict[str, Any]:
    app = state_of(request)
    visible_set(app, company, user)
    return _markdown(app.settings.root, company, _doc_type(doc_type))


@router.put("/{company}/{doc_type}/markdown")
async def upload_markdown(
    request: Request, company: str, doc_type: str, file: UploadFile, user: Me
) -> dict[str, Any]:
    kind = _doc_type(doc_type)
    app = state_of(request)
    if company == "default":
        raise HTTPException(status_code=400, detail="the built-in set cannot be changed")
    new_set = company not in app.templates.existing()
    if new_set:
        if RANK[user.role] < RANK["approver"]:
            raise HTTPException(status_code=403, detail="your role may not do this")
    else:
        managed_set(app, company, user)
    if Path(file.filename or "").suffix.lower() != ".md":
        raise HTTPException(status_code=400, detail="upload a .md template")
    raw = await file.read(MAX_TEMPLATE_BYTES + 1)
    try:
        library.set_markdown_template(app.settings.root, company, kind, raw)
    except InvalidTemplateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if new_set:
        app.templates.create(company, user.name)
    audit(request, user.name, "template.markdown", target=company, doc_type=kind.value)
    return _markdown(app.settings.root, company, kind)


@router.delete("/{company}/{doc_type}/markdown")
def remove_markdown(request: Request, company: str, doc_type: str, user: Me) -> dict[str, Any]:
    kind = _doc_type(doc_type)
    app = state_of(request)
    managed_set(app, company, user)
    if library.remove_markdown_template(app.settings.root, company, kind):
        audit(
            request,
            user.name,
            "template.markdown",
            target=company,
            doc_type=kind.value,
            removed=True,
        )
    return _markdown(app.settings.root, company, kind)
