from pathlib import Path

import pytest

from masterba.guard import Masker
from masterba.impl.agents import (
    CODE_TOOL,
    EDITS_RULE,
    CodeChanges,
    CodeEdits,
    FileEdit,
    FileWrite,
    write_code,
)
from masterba.impl.edits import resolve_edits
from masterba.llm import FakeLLM

SERVICE = "backend/src/orders/order.service.ts"
TEXT = "export class OrderService {\n  total(): number {\n    return 0;\n  }\n}\n"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / SERVICE
    path.parent.mkdir(parents=True)
    path.write_text(TEXT, encoding="utf-8")
    return tmp_path


def edits(*items: tuple[str, str, str], files: list[FileWrite] | None = None) -> CodeEdits:
    return CodeEdits(files=files or [], edits=[FileEdit(path=p, old=o, new=n) for p, o, n in items])


def test_edits_become_the_whole_file_in_order(workspace: Path) -> None:
    answer = edits(
        (SERVICE, "return 0;", "return this.sum();"),
        (SERVICE, "return this.sum();", "return this.sum() + 1;"),
    )
    changes, problems, edited = resolve_edits(workspace, answer)
    assert problems == [] and edited == 1
    assert isinstance(changes, CodeEdits) and changes.edits == []
    assert [f.path for f in changes.files] == [SERVICE]
    assert changes.files[0].content == TEXT.replace("return 0;", "return this.sum() + 1;")
    assert (workspace / SERVICE).read_text(encoding="utf-8") == TEXT  # nothing written yet


def test_whole_files_and_edits_go_together(workspace: Path) -> None:
    new = FileWrite(path="backend/src/orders/sum.ts", content="export const sum = 1;\n")
    changes, problems, _ = resolve_edits(
        workspace, edits((SERVICE, "return 0;", "return 1;"), files=[new])
    )
    assert problems == []
    assert [f.path for f in changes.files] == [new.path, SERVICE]


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        (edits((SERVICE, "return 1;", "x")), "its old text is not in the file"),
        (edits((SERVICE, "}", "x")), "its old text occurs 2 times in the file"),
        (edits(("backend/src/orders/none.ts", "a", "b")), "does not exist"),
        (edits(("../outside.ts", "a", "b")), "does not exist"),
        (
            edits((SERVICE, "return 0;", "x"), files=[FileWrite(path=SERVICE, content="x")]),
            "both in `files` and in `edits`",
        ),
    ],
)
def test_an_edit_that_does_not_apply_refuses_the_answer(
    workspace: Path, answer: CodeEdits, problem: str
) -> None:
    changes, problems, edited = resolve_edits(workspace, answer)
    assert len(problems) == 1 and problem in problems[0] and edited == 0
    assert isinstance(changes, CodeEdits) and changes.edits == []
    assert changes.files == answer.files


def test_a_refused_edit_asks_for_the_whole_file(workspace: Path) -> None:
    _, problems, _ = resolve_edits(
        workspace, edits((SERVICE, "nope", "x"), (SERVICE, "return 0;", "return 1;"))
    )
    assert problems == [
        f"edit 1 of {SERVICE}: its old text is not in the file; nothing of this answer was "
        f"written; send {SERVICE} whole in `files`"
    ]


def test_an_answer_without_edits_is_left_as_it_is(workspace: Path) -> None:
    plain = CodeChanges(files=[FileWrite(path=SERVICE, content="x")])
    assert resolve_edits(workspace, plain) == (plain, [], 0)


def test_an_edit_matches_the_secrets_as_the_model_saw_them(workspace: Path) -> None:
    secret = "sk-ant-api03-" + "a" * 40
    (workspace / SERVICE).write_text(f'const KEY = "{secret}";\n{TEXT}', encoding="utf-8")
    masker = Masker()
    shown = masker.mask((workspace / SERVICE).read_text(encoding="utf-8"))
    assert secret not in shown
    token = shown.split('"')[1]
    answer = edits((SERVICE, f'const KEY = "{token}";\nexport', "const KEY2 = 1;\nexport"))
    changes, problems, _ = resolve_edits(workspace, answer, masker.mask_secrets)
    assert problems == []
    assert changes.files[0].content.startswith("const KEY2 = 1;\nexport class OrderService")


def test_the_coder_is_told_about_edits_only_when_they_are_on() -> None:
    llm = FakeLLM([CodeChanges(), CodeChanges()])
    off = write_code(llm, brief="b")
    on = write_code(llm, brief="b", edits=True)
    assert type(off.value) is CodeChanges and isinstance(on.value, CodeEdits)
    assert [c.tool_name for c in llm.calls] == [CODE_TOOL, CODE_TOOL]
    assert EDITS_RULE not in llm.calls[0].system
    assert llm.calls[1].system == llm.calls[0].system + f"\n\n{EDITS_RULE}"
