"""The design is read for gaps at the end of the Detail Design stage (spec 63 section 3).

The reader, its checks and its gate are those of spec 47 section 4. The last reading is kept in
`design-readiness.json`; an implementation run whose reading would be the same takes it.
"""

import hashlib
import json
from collections.abc import Collection, Sequence
from pathlib import Path

from masterba.impl.readiness import Readiness, ReadinessGap, case_view, checked, review_design
from masterba.impl.stack import conventions
from masterba.llm import LLM, LLMOutputError
from masterba.models import BasicDesignContent, DetailDesignContent, TestCaseItem
from masterba.models.enums import ItemStatus, Level
from masterba.team import Team
from masterba.team.loop import unusable_answer
from masterba.team.models import MessageType
from masterba.trace_store import ProjectStore, get_config
from masterba.trace_store.git import commit_paths

READING_FILE = "design-readiness.json"
READER = "design-reader"
ATTEMPTS = 3
NO_STACK = (
    "No stack is chosen yet. The scaffold of the stack will settle the first administrator, "
    "the sign-in and the names of its own environment values: report none of them as a gap."
)


def time_zone_line(store: ProjectStore) -> str:
    """The line on the time zone every reading and every agent of a run gets (spec 49 3)."""
    return f"\n- The time zone of this project is {get_config(store).time_zone}.\n"


def stack_conventions(store: ProjectStore, stacks_dir: Path, profile_id: str | None) -> str:
    """The conventions the reader gets: the stack's, or a note that none is chosen yet."""
    head = conventions(stacks_dir, profile_id) if profile_id else NO_STACK
    return head + time_zone_line(store)


def chosen_stack(store: ProjectStore) -> str | None:
    """The stack profile of `code/stack.json`, when one was chosen."""
    path = store.path / "code" / "stack.json"
    if not path.is_file():
        return None
    try:
        profile = json.loads(path.read_text(encoding="utf-8")).get("profile")
    except (OSError, ValueError):
        return None
    return str(profile) if profile else None


def reading_key(
    design: str, cases: Sequence[TestCaseItem], conventions_text: str, decisions: Sequence[str]
) -> str:
    """What the reader is given, as a hash: the same key is the same reading (section 3.3)."""
    shown = [case_view(c) for c in cases if c.level in (Level.IT, Level.ST)]
    data = json.dumps([design, shown, conventions_text, list(decisions)], ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def save_reading(store: ProjectStore, run_id: str, key: str, readiness: Readiness) -> None:
    path = store.path / READING_FILE
    data = {"run_id": run_id, "key": key, "readiness": readiness.model_dump(mode="json")}
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    commit_paths(store.root, [path], f"detail({store.project_id}): design read by {run_id}")


def stored_reading(store: ProjectStore, key: str) -> tuple[Readiness, str] | None:
    """The kept reading with its run, when its key is `key`; else None."""
    path = store.path / READING_FILE
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("key") != key:
            return None
        return Readiness.model_validate(data["readiness"]), str(data["run_id"])
    except (OSError, ValueError, KeyError):
        return None


def gap_feedback(gap: ReadinessGap) -> str:
    """One line to the designer and the tester for a gap (section 3.2)."""
    return (
        f"Design readiness: {gap.line()}. Settle it in the Detail Design (an item for the first "
        "account or the start data, the error status and body, the name of the setting), unless "
        "only the Basic Design or the IT and ST cases can; then leave it."
    )


def stored_cases(store: ProjectStore) -> list[TestCaseItem]:
    """The active IT and ST cases of the stored test specifications."""
    from masterba.pipeline.basic import IT_DOC_ID, ST_DOC_ID
    from masterba.pipeline.stage import document_exists
    from masterba.trace_store import get_document

    cases: list[TestCaseItem] = []
    for doc_id in (IT_DOC_ID, ST_DOC_ID):
        if document_exists(store, doc_id):
            _, content = get_document(store, doc_id)
            items = getattr(content, "items", [])
            cases += [
                c for c in items if isinstance(c, TestCaseItem) and c.status is ItemStatus.ACTIVE
            ]
    return cases


def read_gaps(
    store: ProjectStore,
    team: Team,
    llm: LLM,
    *,
    basic: BasicDesignContent,
    detail: DetailDesignContent,
    unit_cases: Sequence[TestCaseItem],
    stacks_dir: Path,
) -> tuple[Readiness | None, str]:
    """Read the design of the stage's draft; the reading and its key (None: nothing usable)."""
    from masterba.pipeline.impl import Inputs, design_lines, full_decisions  # impl imports us

    cases = [*unit_cases, *stored_cases(store)]
    lines = design_lines(Inputs(basic, detail, tuple(cases), {}))
    design = "\n".join(lines.values())
    conventions_text = stack_conventions(store, stacks_dir, chosen_stack(store))
    decisions = full_decisions(store)
    key = reading_key(design, cases, conventions_text, decisions)
    reading = read_design_once(
        team,
        llm,
        design=design,
        cases=cases,
        conventions_text=conventions_text,
        decisions=decisions,
        known=set(lines),
    )
    return reading, key


def read_design_once(
    team: Team,
    llm: LLM,
    *,
    design: str,
    cases: Sequence[TestCaseItem],
    conventions_text: str,
    decisions: Sequence[str],
    known: Collection[str],
) -> Readiness | None:
    """The reading with the gate of spec 47, three attempts, charged to the team."""
    feedback: list[str] = []
    best: Readiness | None = None
    in_force = {d.partition(":")[0] for d in decisions}
    for _ in range(ATTEMPTS):
        if team.budget_exhausted():
            break
        try:
            result = review_design(
                llm,
                design=design,
                cases=cases,
                conventions=conventions_text,
                decisions=decisions,
                feedback=feedback,
            )
        except LLMOutputError as error:
            team.charge(error.input_tokens + error.output_tokens)
            feedback = [f"{unusable_answer(error)}; call the tool with the full structure"]
            continue
        team.charge(result.input_tokens + result.output_tokens)
        best, feedback = checked(result.value, known, cases, in_force)
        if not feedback:
            break
        team.post("gate", READER, MessageType.FEEDBACK, None, "; ".join(feedback)[:2000])
    if best is None:
        team.post(READER, "team", MessageType.FEEDBACK, None, "design readiness: no usable answer")
        return None
    team.post(
        READER,
        "team",
        MessageType.DONE,
        None,
        "; ".join(
            [f"{len(best.gaps)} gap(s), {len(best.manual)} manual case(s)"]
            + [g.line() for g in best.gaps]
        )[:4000],
    )
    return best


__all__ = [
    "NO_STACK",
    "READING_FILE",
    "chosen_stack",
    "gap_feedback",
    "read_design_once",
    "read_gaps",
    "reading_key",
    "save_reading",
    "stack_conventions",
    "stored_reading",
]
