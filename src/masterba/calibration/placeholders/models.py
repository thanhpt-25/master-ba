"""Models of the placeholder report (spec 58 section 3); none is a stored document."""

from enum import StrEnum
from typing import Literal

from pydantic import Field

from masterba.models.base import FrozenModel
from masterba.models.enums import DocType

KEY = r"^[a-z][a-z0-9_]{0,40}$"
SAMPLE_CHARS = 200


class PlaceholderKind(StrEnum):
    EXISTING_FIELD = "existing_field"  # an item field of the type, or a document section
    DOCUMENT_INFO = "document_info"  # a header source of spec 02
    MANUAL = "manual"  # filled by a person (stamp, signature)
    NEW_CONTENT = "new_content"  # content MasterBA does not write yet
    FIXED_TEXT = "fixed_text"  # guidance or boilerplate


class Signal(StrEnum):
    UNMAPPED_COLUMN = "unmapped_column"
    EMPTY_VALUE_CELL = "empty_value_cell"
    FILL_COLOR = "fill_color"
    MARKER_TEXT = "marker_text"
    EXPLICIT_TAG = "explicit_tag"
    CONTENT_CONTROL = "content_control"
    HIGHLIGHTED_RUN = "highlighted_run"
    EMPTY_TABLE = "empty_table"
    INSTRUCTION_PARAGRAPH = "instruction_paragraph"


ValueType = Literal["text", "choice", "date", "number"]


class PlaceholderCandidate(FrozenModel):
    id: str = Field(pattern=r"^C-\d{3,}$")
    location: str = Field(min_length=1)
    label: str = ""
    sample: str = Field(default="", max_length=SAMPLE_CHARS)
    signals: list[Signal] = Field(min_length=1)
    context: str = ""


class PlaceholderClass(FrozenModel):
    candidate: str
    kind: PlaceholderKind
    field: str | None = None
    source: str | None = None
    proposed_key: str | None = None
    value_type: ValueType | None = None
    required: bool | None = None
    reason: str = ""


class Classification(FrozenModel):
    """What the template-analyst agent returns (tool `submit_placeholders`)."""

    classes: list[PlaceholderClass] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class TokenUse(FrozenModel):
    input: int = 0
    output: int = 0
    cached: int = 0


class PlaceholderReport(FrozenModel):
    template: str
    format: Literal["xlsx", "docx"]
    doc_type: DocType
    candidates: list[PlaceholderCandidate] = Field(default_factory=list)
    classes: list[PlaceholderClass] = Field(default_factory=list)
    classified_by: Literal["code", "model"] = "code"
    model: str | None = None
    message: str | None = None
    counts: dict[PlaceholderKind, int] = Field(default_factory=dict)
    new_content: int = 0
    tokens: TokenUse = Field(default_factory=TokenUse)
    warnings: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    injections: list[str] = Field(default_factory=list)  # spec 65 section 3.4


def cut(text: str, limit: int = SAMPLE_CHARS) -> str:
    """One line of at most `limit` characters."""
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"
