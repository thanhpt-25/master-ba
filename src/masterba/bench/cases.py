"""The cases of the quality benchmark (spec 17 section 2).

A case is a folder `benchmarks/cases/<id>/` with `case.json` and the intake it names.
"""

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from pydantic import Field, ValidationError, field_validator

from masterba.models import ProjectConfig
from masterba.models.base import FrozenModel
from masterba.models.enums import DocLanguage, ReviewStage

CASE_FILE = "case.json"
PROJECT_ID = "PRJ-001"
STAGES: tuple[ReviewStage, ...] = (
    ReviewStage.BRD,
    ReviewStage.SRS,
    ReviewStage.BASIC,
    ReviewStage.DETAIL,
)
_CASE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
# Fields a case may not set: the bench sets them itself.
_FIXED = frozenset({"project_id", "document_language", "review_gates"})


class CaseError(ValueError):
    """A case folder that cannot be used."""


class BenchCase(FrozenModel):
    id: str
    title: str = ""
    intake: str
    language: DocLanguage = DocLanguage.JA
    stages: tuple[ReviewStage, ...] = STAGES
    config: dict[str, Any] = Field(default_factory=dict)
    folder: Path = Field(exclude=True)

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not _CASE_ID.match(value):
            raise ValueError("a case id is lower-case letters, digits and hyphens")
        return value

    @field_validator("stages")
    @classmethod
    def _stages(cls, value: tuple[ReviewStage, ...]) -> tuple[ReviewStage, ...]:
        if not value:
            raise ValueError("a case runs at least one stage")
        positions = [STAGES.index(s) for s in value]
        if positions != list(range(len(value))):
            raise ValueError("stages run in order from brd: brd, srs, basic, detail")
        return value

    @property
    def intake_path(self) -> Path:
        return self.folder / self.intake

    def intake_sha256(self) -> str:
        return hashlib.sha256(self.intake_path.read_bytes()).hexdigest()

    def project_config(self) -> ProjectConfig:
        """The project the case runs in; review gates on, so each phase is approved."""
        return ProjectConfig.model_validate(
            {
                "project_id": PROJECT_ID,
                "company_id": "default",
                **self.config,
                "document_language": self.language,
                "review_gates": True,
            }
        )


def load_case(folder: Path) -> BenchCase:
    path = folder / CASE_FILE
    if not path.is_file():
        raise CaseError(f"{folder} has no {CASE_FILE}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CaseError(f"{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise CaseError(f"{path}: a case is a JSON object")
    fixed = _FIXED & set(data.get("config") or {})
    if fixed:
        raise CaseError(f"{path}: config may not set {', '.join(sorted(fixed))}")
    try:
        case = BenchCase.model_validate({**data, "folder": folder})
        case.project_config()
    except ValidationError as exc:
        raise CaseError(f"{path}: {exc}") from exc
    if case.id != folder.name:
        raise CaseError(f"{path}: id {case.id!r} is not the folder's name {folder.name!r}")
    if not case.intake_path.is_file() or case.intake_path.parent != folder:
        raise CaseError(f"{path}: the intake {case.intake!r} is not a file of the case's folder")
    return case


def list_cases(root: Path) -> list[BenchCase]:
    if not root.is_dir():
        raise CaseError(f"{root} is not a folder of benchmark cases")
    return [load_case(p) for p in sorted(root.iterdir()) if (p / CASE_FILE).is_file()]


def find_case(root: Path, case_id: str) -> BenchCase:
    folder = root / case_id
    if not _CASE_ID.match(case_id) or not folder.is_dir():
        known = ", ".join(c.id for c in list_cases(root)) or "none"
        raise CaseError(f"no case {case_id!r} in {root} (cases: {known})")
    return load_case(folder)


__all__ = [
    "BenchCase",
    "CaseError",
    "PROJECT_ID",
    "STAGES",
    "find_case",
    "list_cases",
    "load_case",
]
