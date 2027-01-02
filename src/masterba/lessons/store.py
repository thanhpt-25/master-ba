"""Lessons a person approves from the ledger's candidates (spec 69 sections 2, 3 and 5)."""

import datetime as dt
import hashlib
import json
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from masterba.agents.qa_reviewer import CHECKLIST_DIR, Checklist
from masterba.guard.detect import find
from masterba.lessons.ledger import LedgerRow, build_ledger, stage_runs
from masterba.lessons.report import MIN_PROJECTS, MIN_RUNS, count_keys
from masterba.models.base import FrozenModel

LESSONS = Path("lessons") / "lessons.json"
MAX_PER_ROLE = 15
MAX_SOURCES = 10
TEXT_CHARS = 300
LEARNED_AFTER = 10
JUDGED_AFTER = 3

Status = Literal["pending", "approved", "rejected", "retired"]


class LessonError(ValueError):
    """A lesson that does not exist, or a change the rules of section 3 refuse."""


class Evidence(FrozenModel):
    runs: int = 0
    projects: int = 0
    first_round_runs: int = 0


class Lesson(FrozenModel):
    id: str = Field(pattern=r"^L-\d{4,}$")
    key: str
    source: str
    stage: str
    role: str
    text: str
    status: Status = "pending"
    evidence: Evidence = Field(default_factory=Evidence)
    sources: list[str] = Field(default_factory=list)
    basis: list[str] = Field(default_factory=list)
    check_sha: str = ""
    created: str
    decided: str = ""
    note: str = ""


def load_lessons(root: Path) -> list[Lesson]:
    path = root / LESSONS
    if not path.is_file():
        return []
    return [Lesson.model_validate(x) for x in json.loads(path.read_text(encoding="utf-8"))]


def save_lessons(root: Path, lessons: Sequence[Lesson]) -> Path:
    path = root / LESSONS
    path.parent.mkdir(parents=True, exist_ok=True)
    data = [x.model_dump(mode="json") for x in lessons]
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def checks(folder: Path = CHECKLIST_DIR) -> dict[str, str]:
    """The text of every checklist entry, by its id."""
    out: dict[str, str] = {}
    for path in sorted(folder.glob("*.toml")):
        checklist = Checklist.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
        out.update({c.id: c.text for c in checklist.checks})
    return out


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_id(key: str) -> str | None:
    for prefix in ("qa: ", "review: "):
        if key.startswith(prefix):
            return key[len(prefix) :]
    return None


def lesson_text(key: str, entries: dict[str, str]) -> tuple[str, str] | None:
    """The proposed text and the checklist entry's SHA; None when the entry is gone."""
    check = _check_id(key)
    if check is not None:
        entry = entries.get(check)
        if entry is None:
            return None
        return f"Before you answer, check: {' '.join(entry.split())}"[:TEXT_CHARS], sha(entry)
    body = key.split(": ", 1)[1] if ": " in key else key
    return f"Earlier drafts were refused for this; make sure yours is not: {body}", ""


def _today(today: dt.date | None) -> str:
    return (today or dt.date.today()).isoformat()


def _next_id(lessons: Sequence[Lesson]) -> str:
    top = max((int(x.id[2:]) for x in lessons), default=0)
    return f"L-{top + 1:04d}"


def propose(
    root: Path,
    *,
    rows: Sequence[LedgerRow] | None = None,
    min_runs: int = MIN_RUNS,
    min_projects: int = MIN_PROJECTS,
    entries: dict[str, str] | None = None,
    today: dt.date | None = None,
) -> list[Lesson]:
    """Add a pending lesson for each new candidate key, stage and role; returns the new ones."""
    rows = build_ledger(root) if rows is None else rows
    entries = checks() if entries is None else entries
    lessons = load_lessons(root)
    known = {(x.key, x.stage, x.role) for x in lessons}
    added: list[Lesson] = []
    for count in count_keys(rows):
        if not count.candidate(min_runs, min_projects):
            continue
        found = lesson_text(count.key, entries)
        if found is None:
            continue
        text, check_sha = found
        places = sorted(
            {(r.stage, r.role) for r in rows if r.key == count.key and r.source == count.source}
        )
        for stage, role in places:
            if (count.key, stage, role) in known:
                continue
            lesson = Lesson(
                id=_next_id([*lessons, *added]),
                key=count.key,
                source=count.source,
                stage=stage,
                role=role,
                text=text,
                evidence=Evidence(
                    runs=len(count.runs),
                    projects=len(count.projects),
                    first_round_runs=len(count.first_round),
                ),
                sources=[f"{p} {r}" for p, r in sorted(count.runs)][:MAX_SOURCES],
                check_sha=check_sha,
                created=_today(today),
            )
            added.append(lesson)
            known.add((count.key, stage, role))
    if added:
        save_lessons(root, [*lessons, *added])
    return added


def _replace(root: Path, lesson_id: str, change: dict[str, Any]) -> Lesson:
    lessons = load_lessons(root)
    for i, lesson in enumerate(lessons):
        if lesson.id == lesson_id:
            updated = lesson.model_copy(update=change)
            lessons[i] = updated
            save_lessons(root, lessons)
            return updated
    raise LessonError(f"no lesson {lesson_id}")


def _get(root: Path, lesson_id: str) -> Lesson:
    for lesson in load_lessons(root):
        if lesson.id == lesson_id:
            return lesson
    raise LessonError(f"no lesson {lesson_id}")


def checked_text(text: str) -> str:
    line = " ".join(text.split())
    if not line or "\n" in text.strip() or len(line) > TEXT_CHARS:
        raise LessonError(f"a lesson is one line of at most {TEXT_CHARS} characters")
    found = find(line)
    if found:
        raise LessonError(f"the text holds {found[0].kind} (spec 30); write the lesson without it")
    return line


def approve(
    root: Path,
    lesson_id: str,
    *,
    text: str | None = None,
    rows: Sequence[LedgerRow] | None = None,
    today: dt.date | None = None,
) -> Lesson:
    lesson = _get(root, lesson_id)
    if lesson.status != "pending":
        raise LessonError(f"{lesson_id} is {lesson.status}, not pending")
    same = [
        x
        for x in load_lessons(root)
        if x.status == "approved" and (x.stage, x.role) == (lesson.stage, lesson.role)
    ]
    if len(same) >= MAX_PER_ROLE:
        raise LessonError(
            f"{lesson.stage} {lesson.role} already has {MAX_PER_ROLE} approved lessons: "
            "retire or merge one first"
        )
    rows = build_ledger(root) if rows is None else rows
    basis = sorted({f"{r.project} {r.run_id}" for r in rows} | _runs_of(root, lesson.stage))
    change: dict[str, Any] = {
        "status": "approved",
        "decided": _today(today),
        "basis": basis,
        "text": checked_text(text) if text is not None else lesson.text,
    }
    return _replace(root, lesson_id, change)


def set_aside(
    root: Path,
    lesson_id: str,
    status: Literal["rejected", "retired"],
    note: str = "",
    today: dt.date | None = None,
) -> Lesson:
    lesson = _get(root, lesson_id)
    wanted = "pending" if status == "rejected" else "approved"
    if lesson.status != wanted:
        raise LessonError(f"{lesson_id} is {lesson.status}, not {wanted}")
    line = checked_text(note) if note.strip() else ""
    return _replace(root, lesson_id, {"status": status, "decided": _today(today), "note": line})


def _runs_of(root: Path, stage: str) -> set[str]:
    return {f"{p} {r}" for p, r, s in stage_runs(root) if s == stage}


def after(
    lesson: Lesson,
    rows: Sequence[LedgerRow],
    runs: set[str],
    entries: dict[str, str],
) -> dict[str, Any]:
    """What happened after an approved lesson (section 5); `runs` are those of its stage."""
    basis = set(lesson.basis)
    later = runs - basis
    failed = {
        f"{r.project} {r.run_id}"
        for r in rows
        if r.key == lesson.key and r.stage == lesson.stage and r.first_round == 1
    } & later
    hint = ""
    check = _check_id(lesson.key)
    if lesson.check_sha and check is not None and sha(entries.get(check, "")) != lesson.check_sha:
        hint = "stale"
    elif len(later) >= LEARNED_AFTER and not failed:
        hint = "may_be_learned"
    elif len(later) >= JUDGED_AFTER and lesson.evidence.runs:
        before = lesson.evidence.first_round_runs / lesson.evidence.runs
        if len(failed) / len(later) >= before:
            hint = "not_helping"
    return {"after_runs": len(later), "after_first_round": len(failed), "hint": hint}


def listing(root: Path, status: str | None = None) -> list[dict[str, Any]]:
    lessons = [x for x in load_lessons(root) if status is None or x.status == status]
    if not any(x.status == "approved" for x in lessons):
        return [x.model_dump(mode="json", exclude={"basis"}) for x in lessons]
    rows = build_ledger(root)
    entries = checks()
    everything = stage_runs(root)
    out = []
    for lesson in lessons:
        data = lesson.model_dump(mode="json", exclude={"basis"})
        if lesson.status == "approved":
            runs = {f"{p} {r}" for p, r, s in everything if s == lesson.stage}
            data.update(after(lesson, rows, runs, entries))
        out.append(data)
    return out


__all__ = [
    "LESSONS",
    "MAX_PER_ROLE",
    "Lesson",
    "LessonError",
    "after",
    "approve",
    "checked_text",
    "checks",
    "lesson_text",
    "listing",
    "load_lessons",
    "propose",
    "save_lessons",
    "set_aside",
]
