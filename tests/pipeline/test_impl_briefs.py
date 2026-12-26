"""Spec 47 section 6.4: small briefs, files on request, and what a retry leaves out."""

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from implhelpers import (
    OK,
    code_for,
    d,
    demo_architecture,
    e2e_tests,
    green,
    run,
    slice_tests,
    system_green,
    ut,
)
from implhelpers import SLICE_TESTS as CASES
from masterba.impl import load_profile
from masterba.impl.agents import CodeChanges, FileWrite
from masterba.impl.ledger import RunLedger
from masterba.impl.sandbox import FakeSandbox, SandboxStep
from masterba.impl.stack import STACKS_DIR
from masterba.models import StackChoice
from masterba.models.enums import TeamRunStatus
from masterba.pipeline.impl import run_impl
from masterba.team.impl_briefs import (
    answer_now,
    decision_lines,
    error_files,
    file_list,
    files_to_create,
    shown_files,
    wanted_files,
    within_budget,
)
from masterba.trace_store import ProjectStore
from pipeline.test_impl_pipeline import Models

NEST = StackChoice(profile="nestjs-react")
FIRST = "backend/src/access/application/slice1.service.ts"
UNIT = SandboxStep.TEST_UNIT


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def fake_ctx(root: Path, **more: Any) -> Any:
    return cast(
        Any,
        SimpleNamespace(workspace=root, profile=load_profile(STACKS_DIR, "nestjs-react"), **more),
    )


def sandbox_for_three() -> FakeSandbox:
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3))
    sandbox.add(*system_green())
    return sandbox


def run_three(chain: ProjectStore, second: list[CodeChanges]) -> tuple[Models, Any]:
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), *second, code_for(3, "order-history")],
        light=[slice_tests(1), slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )
    return models, run_impl(chain, models.picker(), sandbox_for_three(), stack=NEST)


def test_a_file_the_coder_asks_for_is_shown_in_full_in_the_same_attempt(
    chain: ProjectStore,
) -> None:
    models, result = run_three(chain, [CodeChanges(needs=[FIRST, "no/such.ts"]), code_for(2)])
    assert result.status is TeamRunStatus.DONE, result.escalations
    first, second = (c.user for c in models.fakes["std"].calls[1:3])
    assert f'<surface path="{FIRST}">' in first and f'<file path="{FIRST}">' not in first
    assert f'<file path="{FIRST}">' in second and f'<surface path="{FIRST}">' not in second
    assert result.stats["SL-02"]["green_attempts"] == 1
    rows = RunLedger(chain.path / "runs" / result.run_id).calls()
    results = [r["result"] for r in rows if r["role"] == "coder"]
    assert results == ["accepted", "asked for files", "accepted", "accepted"]


def test_files_asked_for_are_added_to_those_shown_before(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SL-11 of RUN-0005: the asked files used the budget and pushed out the first ones."""
    monkeypatch.setattr("masterba.team.impl_briefs.FULL_BUDGET", 650)
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), code_for(2), CodeChanges(needs=[FIRST]), code_for(3, "order-history")],
        light=[slice_tests(1), slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )
    result = run_impl(chain, models.picker(), sandbox_for_three(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    first, second = (
        set(re.findall(r'<file path="([^"]+)">', c.user)) for c in models.fakes["std"].calls[2:4]
    )
    assert "backend/src/app.module.ts" in first and FIRST not in first
    assert first | {FIRST} <= second


def test_the_scout_looks_first_in_a_new_slice_that_builds_on_another(chain: ProjectStore) -> None:
    models, result = run_three(chain, [code_for(2)])
    assert result.status is TeamRunStatus.DONE, result.escalations
    # only SL-02 builds on another slice: the first call of its test writer and of its coder
    asked = [c.user.splitlines()[0] for c in models.fakes["scout"].calls]
    assert len(asked) == 2 and all("SL-02" in line for line in asked)


def test_a_file_not_seen_in_full_is_not_overwritten(chain: ProjectStore) -> None:
    rewrite = CodeChanges(
        files=[
            *code_for(2).files,
            FileWrite(path=FIRST, content=f"// @trace {d(1)}\nexport class Lost {{}}\n"),
        ]
    )
    models, result = run_three(chain, [rewrite, code_for(2)])
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert f'<file path="{FIRST}">' in models.fakes["std"].calls[2].user
    text = (chain.path / "code" / "workspace" / FIRST).read_text()
    assert "Slice1" in text and "Lost" not in text


def test_the_stable_part_comes_first_and_holds_no_file(chain: ProjectStore) -> None:
    models, _ = run_three(chain, [code_for(2)])
    call = models.fakes["std"].calls[1]
    head, tail = call.user.split("<!-- end of the stable part -->")
    assert "## Stack conventions" in call.system and "Stack conventions" not in call.user
    assert head.startswith("## Slice SL-02") and "<test_cases>" in head
    assert "<file " not in head and "## Workspace files" in tail
    assert all(tc in head for tc in CASES[2])


def test_the_budget_never_drops_a_file_an_error_names(tmp_path: Path) -> None:
    big = "export const a = 1;\n" + "// filler\n" * 5_000
    for name in ("named", "first", "second"):
        write(tmp_path, f"backend/src/a/{name}.ts", big)
    ctx = fake_ctx(tmp_path)
    paths = [f"backend/src/a/{n}.ts" for n in ("named", "first", "second")]
    lines, full = shown_files(ctx, paths[:1], paths[1:], [])
    assert full == {paths[0]}
    text = "\n".join(lines)
    assert f'<surface path="{paths[1]}">\nexport const a = 1;\n</surface>' in text
    lines, full = shown_files(ctx, [], paths[:1], [], budget=100_000)
    assert full == {paths[0]}


def test_what_fits_nowhere_is_named(tmp_path: Path) -> None:
    write(tmp_path, "backend/src/a/huge.ts", f"export type A = '{'x' * 45_000}';\n")
    lines, full = shown_files(fake_ctx(tmp_path), [], ["backend/src/a/huge.ts"], [])
    assert not full
    assert "ask for them in `needs`: backend/src/a/huge.ts" in "\n".join(lines)


def test_an_answer_with_files_it_has_seen_stands(tmp_path: Path) -> None:
    write(tmp_path, "a.ts", "export const a = 1;\n")
    write(tmp_path, "empty.ts", "\n")
    ctx = fake_ctx(tmp_path)
    new = FileWrite(path="new.ts", content="x")
    old = FileWrite(path="a.ts", content="y")
    assert wanted_files(ctx, CodeChanges(files=[new], needs=["a.ts"]), set()) == []
    assert wanted_files(ctx, CodeChanges(files=[old]), {"a.ts"}) == []
    assert wanted_files(ctx, CodeChanges(files=[old, new]), set()) == ["a.ts"]
    empty = FileWrite(path="empty.ts", content="y")
    assert wanted_files(ctx, CodeChanges(files=[empty]), set()) == []


def test_a_decision_about_another_slice_is_counted_not_shown(tmp_path: Path) -> None:
    ctx = fake_ctx(
        tmp_path,
        decisions=("DR-0003: other", "DR-0002: mine through a link", "DR-0001: general"),
        decision_items={"DR-0003": ("X#item.9",), "DR-0002": ("SRS#item.1",), "DR-0001": ()},
        links={"D#item.1": ("B#item.1",), "B#item.1": ("SRS#item.1",)},
    )
    item = cast(Any, SimpleNamespace(design_refs=["D#item.1"], domain_refs=[], test_ids=[]))
    text = "\n".join(decision_lines(ctx, [item]))
    assert "DR-0002" in text and "DR-0001" in text and "DR-0003" not in text
    assert "1 more decision(s)" in text
    assert "DR-0003" in "\n".join(decision_lines(ctx))


def test_the_closest_decisions_come_first_and_the_rest_is_counted(tmp_path: Path) -> None:
    ctx = fake_ctx(
        tmp_path,
        decisions=(
            "DR-0004: general",
            "DR-0003: far " + "x" * 5_060,
            "DR-0002: near " + "x" * 900,
            "DR-0001: own",
        ),
        decision_items={
            "DR-0003": ("SRS#item.1",),
            "DR-0002": ("B#item.1",),
            "DR-0001": ("TC-UT-0001",),
        },
        links={"D#item.1": ("B#item.1",), "B#item.1": ("SRS#item.1",)},
    )
    item = SimpleNamespace(design_refs=["D#item.1"], domain_refs=[], test_ids=["TC-UT-0001"])
    lines = [x[:9] for x in decision_lines(ctx, cast(Any, [item])) if x.startswith("- ")]
    assert lines == ["- DR-0001", "- DR-0002", "- DR-0003", "- (1 more"]


def test_the_files_an_error_names_use_the_budget_too(tmp_path: Path) -> None:
    for name in ("named", "other"):
        write(tmp_path, f"backend/src/a/{name}.ts", "export const a = 1;\n" + "x" * 600)
    ctx = fake_ctx(tmp_path)
    paths = ["backend/src/a/named.ts", "backend/src/a/other.ts"]
    lines, full = shown_files(ctx, paths[:1], paths[1:], [], budget=1_000)
    assert full == {paths[0]}


def test_the_files_are_listed_by_folder(tmp_path: Path) -> None:
    for name in ("src/a/x.ts", "src/a/y.ts", "src/a/.gitkeep", "readme.md"):
        write(tmp_path, name, "x")
    assert file_list(fake_ctx(tmp_path)) == ["./: readme.md", "src/a/: x.ts, y.ts"]


def test_the_files_the_tests_import_are_listed_with_their_names(tmp_path: Path) -> None:
    unit = "backend/test/unit/identity/ensure.spec.ts"
    write(tmp_path, "backend/src/identity/domain/user.ts", "export class User {}\n")
    write(
        tmp_path,
        unit,
        "import { User } from '../../../src/identity/domain/user';\n"
        "import {\n  EnsureAccountService,\n  type Role as R,\n}"
        " from '../../../src/identity/application/ensure-account.service';\n"
        "import { fakes } from './in-memory';\nimport { it } from '@jest/globals';\n",
    )
    screen = "frontend/src/loan/LoanPage.test.tsx"
    write(tmp_path, screen, "import { LoanPage } from './LoanPage';\nimport './loan.css';\n")
    ctx = fake_ctx(tmp_path)
    assert files_to_create(ctx, [unit, screen]) == {
        "backend/src/identity/application/ensure-account.service.ts": [
            "EnsureAccountService",
            "type Role",
        ],
        "frontend/src/loan/LoanPage.tsx": ["LoanPage"],
    }
    ctx.profile = load_profile(STACKS_DIR, "fastapi-react")
    python = "backend/tests/unit/loan/test_loan.py"
    write(tmp_path, python, "import pytest\nfrom app.loan.domain.loan import Loan, Status\n")
    assert files_to_create(ctx, [python]) == {"backend/app/loan/domain/loan.py": ["Loan", "Status"]}


def test_a_missing_file_goes_back_to_the_coder_before_the_sandbox_runs(
    chain: ProjectStore,
) -> None:
    tests = slice_tests(2)
    unit = tests.files[0]
    line = "import { Slice2 } from '../../../src/access/application/slice2.service';\n"
    tests = tests.model_copy(
        update={
            "files": [
                unit.model_copy(update={"content": line + unit.content}),
                *tests.files[1:],
            ]
        }
    )
    other = CodeChanges(
        files=[
            FileWrite(
                path="backend/src/access/domain/other.ts",
                content=f"// @trace {d(3)}\nexport class Other {{}}\n",
            )
        ]
    )
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), other, code_for(2), code_for(3, "order-history")],
        light=[slice_tests(1), tests, slice_tests(3, "order-history"), e2e_tests()],
    )
    # the sandbox has no answer for a run of the incomplete code
    result = run_impl(chain, models.picker(), sandbox_for_three(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    first, second = (c.user for c in models.fakes["std"].calls[1:3])
    path = "backend/src/access/application/slice2.service.ts"
    assert f"- `{path}` exports Slice2" in first
    assert f"{path} still does not exist, and the tests import Slice2 from it" in second


def test_a_coder_that_keeps_asking_must_write_and_no_test_runs_without_code(
    chain: ProjectStore,
) -> None:
    ask = CodeChanges(needs=[FIRST])
    # the second attempt runs the sandbox once more for nothing if the empty answer counted
    models, result = run_three(chain, [ask, ask, ask, ask, ask, code_for(2)])
    assert result.status is TeamRunStatus.DONE, result.escalations
    calls = [c.user for c in models.fakes["std"].calls[1:7]]
    assert "## Write your answer now" not in calls[0] and "## Write your answer now" in calls[1]
    assert "your answer had no files" in calls[3] and "## Write your answer now" not in calls[3]
    assert result.stats["SL-02"]["green_attempts"] == 2


def test_a_file_asked_for_stays_in_the_briefs_of_the_slice(chain: ProjectStore) -> None:
    """RUN-0025: every attempt asked again for what the one before had been shown."""
    refused = CodeChanges(files=[FileWrite(path="src/App.ts", content="export {};")])
    ask = CodeChanges(needs=[FIRST])
    models, result = run_three(chain, [ask, refused, code_for(2)])
    assert result.status is TeamRunStatus.DONE, result.escalations
    calls = [c.user for c in models.fakes["std"].calls]
    assert result.stats["SL-02"]["green_attempts"] == 2
    assert f'<file path="{FIRST}">' in calls[3]  # the second attempt, without asking
    assert "## Write your answer now" not in calls[3]
    assert f'<file path="{FIRST}">' not in calls[4]  # another slice starts small


def test_asked_files_are_given_up_to_a_budget_and_the_rest_is_named(tmp_path: Path) -> None:
    write(tmp_path, "a.ts", "x" * 50_000)
    write(tmp_path, "b.ts", "x" * 20_000)
    write(tmp_path, "c.ts", "x" * 9_000)
    given, left = within_budget(fake_ctx(tmp_path), ["a.ts", "b.ts", "c.ts"])
    assert (given, left) == (["a.ts", "c.ts"], ["b.ts"])
    assert "not shown: b.ts" in answer_now(left) and "did not fit" not in answer_now([])


def test_the_coder_sees_the_scaffold_context_its_tests_reach_into(chain: ProjectStore) -> None:
    """A slice on `identity`: no domain model names that context (reference run, 2026-12-24)."""
    tests = slice_tests(1)
    line = "import { Ensure } from '../../../src/identity/application/ensure.service';\n"
    unit = tests.files[0].model_copy(update={"content": line + tests.files[0].content})
    tests = tests.model_copy(update={"files": [unit, *tests.files[1:]]})
    made = FileWrite(
        path="backend/src/identity/application/ensure.service.ts",
        content=f"// @trace {d(1)}\nexport class Ensure {{}}\n",
    )
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[
            CodeChanges(files=[*code_for(1).files, made]),
            code_for(2),
            code_for(3, "order-history"),
        ],
        light=[tests, slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )
    result = run_impl(chain, models.picker(), sandbox_for_three(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    asked = models.fakes["std"].calls[0].user
    assert '<surface path="backend/src/identity/application/seed-admin.service.ts">' in asked
    assert '<surface path="backend/src/identity/interface/auth.controller.ts">' in asked


def test_a_file_without_room_is_never_said_to_be_shown(tmp_path: Path) -> None:
    names = [f"backend/src/a/f{n}.ts" for n in range(3)]
    for name in names:
        write(tmp_path, name, f"export type A = '{'x' * 50_000}';\n")
    ctx = fake_ctx(tmp_path)
    lines, full = shown_files(ctx, names, [], [])
    text = "\n".join(lines)
    assert full == {p for p in names if f'<file path="{p}">' in text} == set(names[:2])
    assert f"ask for them in `needs`: {names[2]}" in text
    # so a question for it is a real one, and it comes first in the next brief
    assert wanted_files(ctx, CodeChanges(needs=[names[2]]), full) == [names[2]]
    _, full = shown_files(ctx, [names[2], *names], [], [])
    assert names[2] in full


def test_a_test_file_that_passed_is_not_named_by_the_failure(tmp_path: Path) -> None:
    for name in ("backend/test/unit/a/ok.spec.ts", "backend/test/unit/a/bad.spec.ts"):
        write(tmp_path, name, "it('x', () => {});\n")
    for name in ("Ok", "Bad"):
        write(tmp_path, f"frontend/src/a/{name}.test.tsx", "it('x', () => {});\n")
    output = (
        "PASS unit test/unit/a/ok.spec.ts\n"
        "FAIL unit test/unit/a/bad.spec.ts\n"
        " ✓ src/a/Ok.test.tsx (3 tests) 120ms\n"
        " ❯ src/a/Bad.test.tsx (6 tests | 6 failed) 90ms\n"
        "   ✓ shows a list 3ms\n"
    )
    assert error_files(fake_ctx(tmp_path), [output]) == [
        "backend/test/unit/a/bad.spec.ts",
        "frontend/src/a/Bad.test.tsx",
    ]


def test_the_coder_sees_the_tests_of_its_slice_whatever_it_asked_for(chain: ProjectStore) -> None:
    big = code_for(1).files[0]
    filler = big.model_copy(update={"content": big.content + "// filler\n" * 4_500})
    ask = CodeChanges(needs=[FIRST])
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[
            code_for(1).model_copy(update={"files": [filler, *code_for(1).files[1:]]}),
            ask,
            code_for(2),
            code_for(3, "order-history"),
        ],
        light=[slice_tests(1), slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )
    result = run_impl(chain, models.picker(), sandbox_for_three(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    brief = models.fakes["std"].calls[2].user
    assert f'<file path="{FIRST}">' in brief
    for f in slice_tests(2).files:
        assert f'<file path="{f.path}">' in brief


def test_a_refused_first_answer_of_the_test_writer_does_not_shrink_its_brief(
    chain: ProjectStore,
) -> None:
    refused = slice_tests(2)
    secret = refused.files[0].model_copy(update={"content": "// ⟦SECRET-1⟧\n"})
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), code_for(2), code_for(3, "order-history")],
        light=[
            slice_tests(1),
            refused.model_copy(update={"files": [secret]}),
            slice_tests(2),
            slice_tests(3, "order-history"),
            e2e_tests(),
        ],
    )
    result = run_impl(chain, models.picker(), sandbox_for_three(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    first, second = (c.user for c in models.fakes["light"].calls[1:3])
    assert f'<surface path="{FIRST}">' in first
    assert second.startswith(first.rstrip())
