"""Spec 47 section 6.4: small briefs, files on request, and what a retry leaves out."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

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
from masterba.team.impl_briefs import decision_lines, file_list, shown_files, wanted_files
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
    assert lines == ["- DR-0001", "- DR-0002", "- DR-0003", "- (1 more "]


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
