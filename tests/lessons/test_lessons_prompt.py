"""Spec 69 section 4: the approved lessons of a stage and role, in its system prompt."""

from pydantic import BaseModel

from masterba.lessons.prompt import HEADING, WithLessons, approved_for, lesson_section
from masterba.lessons.store import Lesson
from masterba.llm import FakeLLM


def lesson(n: int, status: str = "approved", stage: str = "SRS", role: str = "writer") -> Lesson:
    return Lesson(
        id=f"L-{n:04d}",
        key=f"qa: SRS-0{n}",
        source="qa",
        stage=stage,
        role=role,
        text=f"lesson {n}",
        status=status,  # type: ignore[arg-type]
        created="2027-01-02",
    )


LESSONS = [
    lesson(1),
    lesson(2, status="pending"),
    lesson(3, role="designer"),
    lesson(4, stage="BRD"),
    lesson(5),
]


def test_only_the_approved_lessons_of_the_stage_and_role() -> None:
    assert [x.id for x in approved_for(LESSONS, "SRS", "writer")] == ["L-0001", "L-0005"]
    section = lesson_section(LESSONS, "SRS", "writer")
    assert section.startswith(HEADING)
    assert section.endswith("- lesson 1\n- lesson 5")
    assert lesson_section(LESSONS, "SRS", "tester") == ""


class Out(BaseModel):
    ok: bool


def test_with_lessons_adds_the_section_to_the_system_prompt_only() -> None:
    fake = FakeLLM([Out(ok=True), Out(ok=True)])
    model = WithLessons(fake, "## Lessons from earlier runs\n\n- x")
    model.generate(system="base", user="ask", output=Out, tool_name="t")
    WithLessons(fake, "").generate(system="base", user="ask", output=Out, tool_name="t")
    assert fake.calls[0].system == "base\n\n## Lessons from earlier runs\n\n- x"
    assert fake.calls[0].user == "ask"
    assert fake.calls[1].system == "base"
