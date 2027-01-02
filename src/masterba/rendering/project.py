"""Render a stored document into the project folder and commit it (spec 02 section 3)."""

from dataclasses import replace
from pathlib import Path

from masterba.models import Document, Payload, payload_diagrams
from masterba.rendering.context import RenderContext
from masterba.rendering.diagram_images import (
    CACHE_DIR,
    DiagramRenderer,
    default_renderer,
    diagram_images,
)
from masterba.rendering.docx_template import docx_document, resolve_docx
from masterba.rendering.engine import render_document
from masterba.rendering.errors import TemplateNotFoundError
from masterba.rendering.history import build_context
from masterba.rendering.markdown import markdown_document
from masterba.rendering.md_template import resolve_markdown_template
from masterba.rendering.template import resolve_template
from masterba.rendering.xlsxio import workbook_bytes
from masterba.trace_store import ProjectStore, get_config, get_document
from masterba.trace_store.git import commit_paths


def render_bytes(
    store: ProjectStore,
    doc_id: str,
    templates_root: Path,
    version: int | None = None,
    company_id: str | None = None,
) -> bytes:
    """The workbook of a stored version as it renders now, written nowhere (spec 28 section 4).

    `company_id` renders with another template set than the project's (a preview, spec 29).
    """
    doc, content = get_document(store, doc_id, version)
    company = company_id or get_config(store).company_id
    template = resolve_template(templates_root, company, doc.type)
    context, _ = with_pictures(store, content, build_context(store, doc, content), write=False)
    return workbook_bytes(render_document(doc, content, template, context))


def with_pictures(
    store: ProjectStore,
    content: Payload,
    context: RenderContext,
    write: bool,
    renderer: DiagramRenderer | None = None,
) -> tuple[RenderContext, list[Path]]:
    """`context` with the diagram pictures of `content` (spec 34), and the cache files written.

    The renderer is looked up only when a picture is missing from `projects/<id>/diagrams/`.
    """
    diagrams = payload_diagrams(content)
    if not diagrams:
        return context, []
    cache_dir = store.path / CACHE_DIR
    lazy = _LazyRenderer(renderer)
    images, written = diagram_images(diagrams, cache_dir, lazy, write)
    return replace(context, images=images), written


class _LazyRenderer:
    """Finds the browser on the first picture that is not cached."""

    def __init__(self, renderer: DiagramRenderer | None) -> None:
        self._renderer = renderer
        self._looked = renderer is not None

    def render(self, source: str) -> bytes | None:
        if not self._looked:
            self._renderer = default_renderer()
            self._looked = True
        return self._renderer.render(source) if self._renderer else None


def xlsx_path(store: ProjectStore, doc: Document) -> Path:
    """Where the committed workbook of a document version lives."""
    return store.path / "xlsx" / doc.type.value.lower() / f"{doc.id}.v{doc.version}.xlsx"


def markdown_path(store: ProjectStore, doc: Document) -> Path:
    """Where the committed Markdown of a document version lives (spec 32 section 4)."""
    return store.path / "md" / doc.type.value.lower() / f"{doc.id}.v{doc.version}.md"


def docx_path(store: ProjectStore, doc: Document) -> Path:
    """Where the committed Word document of a version lives, when its set has a Word template."""
    return store.path / "docx" / doc.type.value.lower() / f"{doc.id}.v{doc.version}.docx"


def docx_bytes(
    store: ProjectStore,
    doc_id: str,
    templates_root: Path,
    version: int | None = None,
    company_id: str | None = None,
) -> bytes:
    """The Word document of a stored version as it renders now, written nowhere (spec 60)."""
    doc, content = get_document(store, doc_id, version)
    company = company_id or get_config(store).company_id
    template = resolve_docx(templates_root, company, doc.type)
    if template is None:
        raise TemplateNotFoundError(f"the set {company} has no Word template of {doc.type.value}")
    return docx_document(doc, content, build_context(store, doc, content), template)


def write_rendered(
    store: ProjectStore,
    templates_root: Path,
    company_id: str,
    doc: Document,
    content: Payload,
    revised_by: str | None = None,
) -> list[Path]:
    """Write the workbook and the Markdown of one version with `company_id` (no commit)."""
    template = resolve_template(templates_root, company_id, doc.type)
    md_template = resolve_markdown_template(templates_root, company_id, doc.type)
    context = build_context(store, doc, content, revised_by)
    # Pictures are drawn first: a cache file is harmless if the render below fails.
    context, pictures = with_pictures(store, content, context, write=True)
    # All are rendered before anything is written, so a failure leaves no file behind.
    files = {
        xlsx_path(store, doc): workbook_bytes(render_document(doc, content, template, context)),
        markdown_path(store, doc): markdown_document(doc, content, context, md_template).encode(),
    }
    word = resolve_docx(templates_root, company_id, doc.type)
    if word is not None:  # spec 60: a set with a Word template issues it with the others
        files[docx_path(store, doc)] = docx_document(doc, content, context, word)
    for path, data in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return [*files, *pictures]


def render_to_project(
    store: ProjectStore,
    doc_id: str,
    templates_root: Path,
    version: int | None = None,
    revised_by: str | None = None,
) -> Path:
    """Write `xlsx/<type>/<DOC_ID>.v<n>.xlsx` and `md/<type>/<DOC_ID>.v<n>.md` as one commit.

    `revised_by` is the DR that wrote this version, while its propagation progress does not
    list the version yet (spec 19 section 1).
    """
    doc, content = get_document(store, doc_id, version)
    company = get_config(store).company_id
    paths = write_rendered(store, templates_root, company, doc, content, revised_by)
    commit_paths(store.root, paths, f"render({store.project_id}): xlsx {doc.id} v{doc.version}")
    return paths[0]
