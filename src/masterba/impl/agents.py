"""The model calls of the implementation team (spec 44 section 4).

Every agent answers through one forced tool call. Code assigns every id afterwards: the
architect names its elements and slices with keys and positions, never with `BC-`/`SL-` ids.
"""

from collections.abc import Sequence

from pydantic import Field

from masterba.agents.requirements_analyst import REPO_ROOT, load_system_prompt
from masterba.llm import LLM, LLMResult
from masterba.models import DomainKind
from masterba.models.base import FrozenModel
from masterba.models.ids import ItemRef, TcId

PROMPTS = REPO_ROOT / "agents"
ARCHITECT_TOOL = "submit_architecture"
TESTS_TOOL = "submit_tests"
CODE_TOOL = "submit_code"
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
    left_out: list[LeftOut] = Field(default_factory=list)


class FileWrite(FrozenModel):
    path: str = Field(min_length=1)
    content: str


class FileChanges(FrozenModel):
    """Whole files to write and paths to delete, relative to the workspace root."""

    files: list[FileWrite] = Field(default_factory=list)
    delete: list[str] = Field(default_factory=list)
    note: str = ""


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


def write_tests(llm: LLM, *, brief: str, feedback: Sequence[str] = ()) -> LLMResult[FileChanges]:
    system = load_system_prompt(PROMPTS / "impl-test-writer.md")
    user = brief + _feedback(feedback, "Your previous tests were sent back")
    return llm.generate(system=system, user=user, output=FileChanges, tool_name=TESTS_TOOL)


def write_code(llm: LLM, *, brief: str, feedback: Sequence[str] = ()) -> LLMResult[FileChanges]:
    system = load_system_prompt(PROMPTS / "impl-coder.md")
    user = brief + _feedback(feedback, "The last run failed; make these pass")
    return llm.generate(system=system, user=user, output=FileChanges, tool_name=CODE_TOOL)
