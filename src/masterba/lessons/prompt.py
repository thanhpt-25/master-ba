"""Approved lessons in the system prompt of the agent they are for (spec 69 section 4)."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from masterba.lessons.store import Lesson, load_lessons
from masterba.llm.base import LLM, LLMResult
from masterba.trace_store import ProjectStore, get_config

T = TypeVar("T", bound=BaseModel)

HEADING = "## Lessons from earlier runs"
INTRO = (
    "Earlier runs of this stage were stopped for these in their first round. Check your answer "
    "against each before you submit it."
)


def approved_for(lessons: Sequence[Lesson], stage: str, role: str) -> list[Lesson]:
    return [x for x in lessons if x.status == "approved" and (x.stage, x.role) == (stage, role)]


def lesson_section(lessons: Sequence[Lesson], stage: str, role: str) -> str:
    """The section for one stage and role; empty when it has no approved lesson."""
    picked = approved_for(lessons, stage, role)
    if not picked:
        return ""
    lines = "\n".join(f"- {x.text}" for x in picked)
    return f"{HEADING}\n\n{INTRO}\n\n{lines}"


def work_tree(store: ProjectStore) -> Path:
    return store.root.parent


def project_section(store: ProjectStore, stage: str, role: str) -> str:
    """The section for a project's run: none when `ProjectConfig.lessons` is off."""
    if not get_config(store).lessons:
        return ""
    try:
        lessons = load_lessons(work_tree(store))
    except (OSError, ValueError):
        return ""
    return lesson_section(lessons, stage, role)


@dataclass(frozen=True)
class WithLessons:
    """A model whose system prompt ends with a section; the section is the same in every call."""

    inner: LLM
    section: str

    def generate(self, *, system: str, user: str, output: type[T], tool_name: str) -> LLMResult[T]:
        if self.section:
            system = f"{system}\n\n{self.section}"
        return self.inner.generate(system=system, user=user, output=output, tool_name=tool_name)


def with_lessons(llm: LLM, store: ProjectStore, stage: str, role: str) -> LLM:
    """`llm` with the approved lessons of the stage and role, or `llm` itself with none."""
    section = project_section(store, stage, role)
    return WithLessons(llm, section) if section else llm


__all__ = [
    "HEADING",
    "WithLessons",
    "approved_for",
    "lesson_section",
    "project_section",
    "with_lessons",
    "work_tree",
]
