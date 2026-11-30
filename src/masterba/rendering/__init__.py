"""Deterministic rendering: Excel (specs/02-excel-rendering.md) and Markdown (spec 31)."""

from masterba.rendering.engine import render_document
from masterba.rendering.errors import (
    InvalidTemplateError,
    RenderError,
    RenderValidationError,
    TemplateNotFoundError,
)
from masterba.rendering.markdown import markdown_document, markdown_filename, render_markdown
from masterba.rendering.project import render_bytes, render_to_project
from masterba.rendering.template import ResolvedTemplate, load_template, resolve_template
from masterba.rendering.xlsxio import workbook_bytes

__all__ = [
    "InvalidTemplateError",
    "RenderError",
    "RenderValidationError",
    "ResolvedTemplate",
    "TemplateNotFoundError",
    "load_template",
    "markdown_document",
    "markdown_filename",
    "render_document",
    "render_markdown",
    "render_bytes",
    "render_to_project",
    "resolve_template",
    "workbook_bytes",
]
