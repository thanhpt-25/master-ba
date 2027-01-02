"""The model calls of the implementation team (spec 44 section 4).

Every agent answers through one forced tool call. Code assigns every id afterwards: the
architect names its elements and slices with keys and positions, never with `BC-`/`SL-` ids.
"""

import json
from collections.abc import Sequence
from typing import Literal

from pydantic import Field, field_validator

from masterba.agents.requirements_analyst import REPO_ROOT, load_system_prompt
from masterba.llm import LLM, LLMResult
from masterba.models import DomainKind
from masterba.models.base import FrozenModel
from masterba.models.ids import ItemRef, TcId

PROMPTS = REPO_ROOT / "agents"
ARCHITECT_TOOL = "submit_architecture"
SPLIT_TOOL = "submit_slice_split"
TESTS_TOOL = "submit_tests"
CODE_TOOL = "submit_code"
ANSWER_TOOL = "submit_answer"
REVIEW_TOOL = "submit_code_review"
PICKS_TOOL = "submit_file_picks"
_KEY = r"^[a-z][a-z0-9_]{0,39}$"


class DraftElement(FrozenModel):
    key: str = Field(pattern=_KEY)
    kind: DomainKind
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    invariants: list[str] = Field(default_factory=list)
    # A repository: the key of the aggregate it stores.
    aggregate: str | None = None
    design_refs: list[ItemRef] = Field(min_length=1)


class DraftContext(FrozenModel):
    name: str = Field(pattern=_KEY)  # the machine name; the folder follows the stack's case
    description: str = ""
    elements: list[DraftElement] = Field(default_factory=list)


class DraftSlice(FrozenModel):
    title: str = Field(min_length=1)
    elements: list[str] = Field(default_factory=list)  # element keys
    design_refs: list[ItemRef] = Field(min_length=1)
    test_ids: list[TcId] = Field(default_factory=list)
    depends_on: list[int] = Field(default_factory=list)  # 1-based positions of earlier slices


class LeftOut(FrozenModel):
    """A detail design item that needs no code of its own (a policy, a note), with why."""

    ref: ItemRef
    reason: str = Field(min_length=1)


class ArchitectDraft(FrozenModel):
    contexts: list[DraftContext] = Field(min_length=1)
    slices: list[DraftSlice] = Field(min_length=1)
    # 1-based positions of the slices to build and prove first (spec 47 section 5.1)
    first_path: list[int] = Field(default_factory=list)
    left_out: list[LeftOut] = Field(default_factory=list)


class SlicePart(FrozenModel):
    """One part of a slice that stalled (spec 45 section 4.1)."""

    title: str = Field(min_length=1)
    elements: list[str] = Field(default_factory=list)  # domain refs of the slice (BC-01#...)
    design_refs: list[ItemRef] = Field(min_length=1)
    test_ids: list[TcId] = Field(default_factory=list)
    depends_on: list[int] = Field(default_factory=list)  # 1-based positions of earlier parts


class SliceSplit(FrozenModel):
    """The architect's re-plan of one slice: two to four smaller slices in its place."""

    parts: list[SlicePart] = Field(min_length=2, max_length=4)
    rationale: str = Field(min_length=1)


class FileWrite(FrozenModel):
    path: str = Field(min_length=1)
    content: str


def _read_json_text(value: object) -> object:
    """Some models write a list as JSON text; read it before the schema check."""
    if isinstance(value, str):
        try:
            return json.loads(value, strict=False)
        except ValueError:
            return value
    return value


class FileChanges(FrozenModel):
    """Whole files to write and paths to delete, relative to the workspace root."""

    files: list[FileWrite] = Field(default_factory=list)
    delete: list[str] = Field(default_factory=list)
    note: str = ""
    # Files to see in full before answering (spec 47 section 6.4).
    needs: list[str] = Field(default_factory=list)
    # The end-to-end writer only: a case that cannot be set up yet, and the id of the slice it
    # waits for (spec 47 section 5.6).
    later: dict[str, str] = Field(default_factory=dict)
    # The end-to-end writer only: a case about data from before the introduction, and why no
    # test can set it up (spec 47 section 4).
    manual: dict[str, str] = Field(default_factory=dict)

    @field_validator("files", "delete", "needs", "later", "manual", mode="before")
    @classmethod
    def _json_text(cls, value: object) -> object:
        return _read_json_text(value)


class FilePicks(FrozenModel):
    """The files a role has to see in full, the most useful first (spec 47 section 6.5)."""

    files: list[str] = Field(default_factory=list)

    @field_validator("files", mode="before")
    @classmethod
    def _json_text(cls, value: object) -> object:
        return _read_json_text(value)


class CoderQuestion(FrozenModel):
    """The coder thinks the test of this case is wrong; the test writer answers."""

    test_id: TcId
    question: str = Field(min_length=1)


class Dispute(FrozenModel):
    """A finding of the reviewer that the coder shows to be wrong (spec 47 section 6.12)."""

    checklist_id: str = Field(min_length=1)
    path: str | None = None  # the file the finding names
    reason: str = Field(min_length=1)  # the file and line that show it


class CodeChanges(FileChanges):
    """The coder's answer: files, questions about tests, and findings it shows to be wrong."""

    questions: list[CoderQuestion] = Field(default_factory=list)
    disputes: list[Dispute] = Field(default_factory=list)


class FileEdit(FrozenModel):
    """A change of part of a file (spec 72): `old` occurs exactly once in it and becomes `new`."""

    path: str = Field(min_length=1)
    old: str = Field(min_length=1)
    new: str


class CodeEdits(CodeChanges):
    """The coder's answer when edits are on (spec 72): whole files, or edits of existing ones."""

    edits: list[FileEdit] = Field(default_factory=list)

    @field_validator("edits", mode="before")
    @classmethod
    def _edits_text(cls, value: object) -> object:
        return _read_json_text(value)


EDITS_RULE = """## Edits instead of whole files

To change part of an existing file, put an edit in `edits` instead of the whole file in `files`:
`path`, `old` (text copied exactly from the file as shown under "File contents", with its
indentation, long enough to occur only once in the file) and `new` (the text that replaces it).
Edits of one file are applied in order, each to the file as the edits before it left it. Keep
`old` short: a few lines around the change. Put a new file, or a file you change in most of its
lines, whole in `files`; never list a path in both `files` and `edits`. When an edit is refused
(its `old` text is not found or is found more than once), send that file whole in `files`."""


class CodeIssue(FrozenModel):
    checklist_id: str = Field(min_length=1)
    severity: Literal["blocking", "advisory"]
    path: str | None = None  # a file of the diff, or None for the slice as a whole
    message: str = Field(min_length=1)
    action_required: str | None = None
    # The slice still to be built that alone can write what is missing (spec 47 section 5.6).
    later: str | None = None


class CodeReview(FrozenModel):
    issues: list[CodeIssue]  # required: no list is no verdict (spec 51 section 2)


def _feedback(lines: Sequence[str], title: str) -> str:
    if not lines:
        return ""
    body = "\n".join(f"- {line}" for line in lines)
    return f"\n\n## {title}\n\n{body}\n"


def propose_architecture(
    llm: LLM, *, documents: str, conventions: str, feedback: Sequence[str] = ()
) -> LLMResult[ArchitectDraft]:
    system = load_system_prompt(PROMPTS / "impl-architect.md")
    user = (
        f"## Stack conventions\n\n{conventions}\n\n## Approved documents\n\n{documents}"
        + _feedback(feedback, "Your previous answer failed these checks; fix every one")
    )
    return llm.generate(system=system, user=user, output=ArchitectDraft, tool_name=ARCHITECT_TOOL)


def split_slice(
    llm: LLM, *, brief: str, conventions: str, feedback: Sequence[str] = ()
) -> LLMResult[SliceSplit]:
    system = load_system_prompt(PROMPTS / "impl-split.md")
    user = f"## Stack conventions\n\n{conventions}\n\n{brief}" + _feedback(
        feedback, "Your previous split failed these checks; fix every one"
    )
    return llm.generate(system=system, user=user, output=SliceSplit, tool_name=SPLIT_TOOL)


def _with_conventions(prompt: str, conventions: str) -> str:
    """The prompt and the conventions: the same in every call, so they come first."""
    system = load_system_prompt(PROMPTS / prompt)
    return f"{system}\n\n## Stack conventions\n\n{conventions}" if conventions else system


def pick_files(llm: LLM, *, brief: str) -> LLMResult[FilePicks]:
    """The file scout: which files a role needs, from a short brief (spec 47 section 6.5)."""
    system = load_system_prompt(PROMPTS / "impl-file-scout.md")
    return llm.generate(system=system, user=brief, output=FilePicks, tool_name=PICKS_TOOL)


def write_tests(
    llm: LLM, *, brief: str, feedback: Sequence[str] = (), conventions: str = ""
) -> LLMResult[FileChanges]:
    system = _with_conventions("impl-test-writer.md", conventions)
    user = brief + _feedback(feedback, "Your previous tests were sent back")
    return llm.generate(system=system, user=user, output=FileChanges, tool_name=TESTS_TOOL)


def write_code(
    llm: LLM,
    *,
    brief: str,
    feedback: Sequence[str] = (),
    rules: str = "",
    conventions: str = "",
    edits: bool = False,
) -> LLMResult[CodeChanges]:
    """`edits`: the coder may answer with edits of existing files (spec 72)."""
    system = _with_conventions("impl-coder.md", conventions)
    if rules:
        system += f"\n\n## What the reviewer will check\n\n{rules}"
    user = brief + _feedback(feedback, "Fix these before anything else")
    output: type[CodeChanges] = CodeEdits if edits else CodeChanges
    if edits:
        system += f"\n\n{EDITS_RULE}"
    return llm.generate(system=system, user=user, output=output, tool_name=CODE_TOOL)


def write_e2e_tests(
    llm: LLM, *, brief: str, feedback: Sequence[str] = (), conventions: str = ""
) -> LLMResult[FileChanges]:
    """The end-to-end writer: Playwright tests of the ST cases, after the last slice."""
    system = _with_conventions("impl-e2e-writer.md", conventions)
    user = brief + _feedback(feedback, "Your previous tests were sent back")
    return llm.generate(system=system, user=user, output=FileChanges, tool_name=TESTS_TOOL)


def answer_questions(
    llm: LLM,
    *,
    brief: str,
    questions: Sequence[CoderQuestion],
    prompt: str = "impl-test-writer.md",
    conventions: str = "",
) -> LLMResult[FileChanges]:
    """The test writer (or the e2e writer) answers the coder: a note, and changed test files."""
    system = _with_conventions(prompt, conventions)
    asked = "\n".join(f"- {q.test_id}: {q.question}" for q in questions)
    user = (
        f"{brief}\n\n## Questions of the coder about your tests\n\n{asked}\n\n"
        "Answer in `note`. If a test is wrong against the design, return the corrected test "
        "files in `files`; if it is right, return no files, begin `note` with `KEEP` and "
        "explain what the code must do."
    )
    return llm.generate(system=system, user=user, output=FileChanges, tool_name=ANSWER_TOOL)


def _disputed(disputes: Sequence[Dispute]) -> str:
    if not disputes:
        return ""
    lines = "\n".join(f"- [{d.checklist_id}] {d.path or 'slice'}: {d.reason}" for d in disputes)
    return f"## Findings the coder disputes\n\n{lines}\n\n"


def review_code(
    llm: LLM,
    *,
    system: str,
    brief: str,
    diff: str,
    gates: Sequence[str],
    disputes: Sequence[Dispute] = (),
    feedback: Sequence[str] = (),
) -> LLMResult[CodeReview]:
    checks = "\n".join(f"- {line}" for line in gates) or "- (no advisory)"
    user = (
        f"{brief}\n\n## Gate advisories\n\n{checks}\n\n{_disputed(disputes)}"
        f"## Diff of this slice\n\n<diff>\n{diff}\n</diff>"
        f"{_feedback(feedback, 'Your previous review was unusable')}"
    )
    return llm.generate(system=system, user=user, output=CodeReview, tool_name=REVIEW_TOOL)
