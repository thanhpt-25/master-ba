"""The e2e writer judges the failing ST cases before the coder is asked (spec 47 section 6.6)."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from implhelpers import IT_IDS, OK, ST_IDS, demo_architecture, e2e_tests, green, run, system_green
from masterba.impl.agents import FileChanges
from masterba.impl.sandbox import FakeSandbox, SandboxResult
from masterba.impl.stack import STACKS_DIR, load_profile
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import run_impl
from masterba.team.impl_loop import _SliceState
from masterba.team.impl_system import _undo_tests
from masterba.trace_store import ProjectStore
from pipeline.test_impl_pipeline import NEST, Models
from pipeline.test_impl_system import IT, SLICE_CODE, SLICE_TESTS, ST, causes, fix, slices_green

HIDDEN = {
    ST_IDS[0]: "no table Locator: getByRole('table')",
    ST_IDS[1]: "no button Locator: getByText('登録')",
    ST_IDS[2]: "refused: 20文字以内",
}


def failing(*ids: str) -> SandboxResult:
    result = causes(ST, {tc: HIDDEN[tc] for tc in ids}, [tc for tc in ST_IDS if tc not in ids])
    cases = tuple(
        replace(c, detail="> 12 | await expect(table)", page="- alert: 権限がありません")
        if c.tc_ids[0] in ids
        else c
        for c in result.cases
    )
    return replace(result, cases=cases)


def corrected(note: str) -> FileChanges:
    tests = e2e_tests()
    changed = tests.files[0].model_copy(update={"content": tests.files[0].content + "\n// v2"})
    return tests.model_copy(update={"files": [changed], "note": note})


def models(*judged: FileChanges, fixes: int = 0) -> Models:
    return Models(
        strong=[demo_architecture(), *[OK] * 6],
        std=[*SLICE_CODE, *(fix(f"export class Fix{n} {{}}\n") for n in range(fixes))],
        light=[*SLICE_TESTS, e2e_tests(), *judged],
    )


def start(first: SandboxResult) -> FakeSandbox:
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS), first)
    return sandbox


def test_wrong_tests_of_several_causes_are_corrected_in_one_call(chain: ProjectStore) -> None:
    team = models(corrected("The tests signed in with the wrong account."))
    sandbox = start(failing(*ST_IDS[:3]))
    sandbox.add(run(ST, passed=ST_IDS))
    result = run_impl(chain, team.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert len(team.fakes["std"].calls) == 3  # the slices only: no call of the coder
    brief = team.fakes["light"].calls[4].user
    for tc in ST_IDS[:3]:
        assert f"{tc}: {HIDDEN[tc][:8]}" in brief
    assert "> 12 | await expect(table)" in brief and "- alert: 権限がありません" in brief
    assert 'file path="e2e/tests/system.e2e.ts"' in brief


def test_a_fault_of_the_app_goes_to_the_coder_with_the_report(chain: ProjectStore) -> None:
    team = models(corrected(f"{ST_IDS[2]}: accounts.controller.ts sends the user id"), fixes=1)
    sandbox = start(failing(*ST_IDS[:3]))
    sandbox.add(failing(ST_IDS[2]), *green(1, 2, 3), *system_green())
    result = run_impl(chain, team.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    asked = team.fakes["std"].calls[3].user
    assert "accounts.controller.ts sends the user id" in asked
    shown = asked.split("<test_cases>")[1].split("</test_cases>")[0]
    assert ST_IDS[2] in shown and ST_IDS[0] not in shown


def test_a_correction_that_breaks_a_passing_case_comes_back_once(chain: ProjectStore) -> None:
    """Two cases gained do not pay for one lost (section 6.7)."""
    team = models(corrected("Rewrote the helper."), corrected("Kept the helper."))
    sandbox = start(failing(*ST_IDS[:2]))
    sandbox.add(failing(ST_IDS[2]), run(ST, passed=ST_IDS))
    result = run_impl(chain, team.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    again = team.fakes["light"].calls[5].user
    assert "was undone" in again and f"{ST_IDS[2]}: refused" in again
    assert "// v2" not in again.split("## File contents")[1]


def test_a_second_correction_that_breaks_a_case_leaves_the_old_tests(chain: ProjectStore) -> None:
    team = models(corrected("One."), corrected("Two."), fixes=1)
    sandbox = start(failing(ST_IDS[0]))
    sandbox.add(failing(ST_IDS[2]), failing(ST_IDS[2]), *green(1, 2, 3), *system_green())
    result = run_impl(chain, team.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    text = (chain.path / "code" / "workspace" / "e2e/tests/system.e2e.ts").read_text()
    assert "// v2" not in text
    assert "broke a passing case and was undone" in team.fakes["std"].calls[3].user


def test_the_report_is_used_again_when_nothing_moved(chain: ProjectStore) -> None:
    team = models(FileChanges(note=f"KEEP {ST_IDS[0]}: the page needs a table"), fixes=2)
    sandbox = start(failing(ST_IDS[0]))
    sandbox.add(*green(1, 2, 3), *green(1, 2, 3), *system_green())
    sandbox.add_probe(failing(ST_IDS[0]), run(ST, passed=ST_IDS[:1]))
    result = run_impl(chain, team.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert len(team.fakes["light"].calls) == 5  # one judgement for two fixes
    assert "the page needs a table" in team.fakes["std"].calls[4].user


def test_the_writer_gets_the_files_it_asks_for_and_a_refusal_once(chain: ProjectStore) -> None:
    need = "backend/src/identity/infrastructure/bcrypt-password-hasher.ts"
    bad = corrected("x")
    file = bad.files[0]
    bad = bad.model_copy(
        update={"files": [file.model_copy(update={"content": "process.env.NOBODY_SET"})]}
    )
    team = models(FileChanges(needs=[need]), bad, corrected("Fixed."))
    sandbox = start(failing(ST_IDS[0]))
    sandbox.add(run(ST, passed=ST_IDS))
    result = run_impl(chain, team.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    calls = [c.user for c in team.fakes["light"].calls[4:]]
    assert f'file path="{need}"' in calls[1]
    assert "was refused" in calls[2] and "NOBODY_SET" in calls[2]


def test_a_regression_takes_back_the_changed_test_of_the_broken_case(tmp_path: Path) -> None:
    ctx = SimpleNamespace(profile=load_profile(STACKS_DIR, "nestjs-react"), workspace=tmp_path)
    folder = tmp_path / "backend/test/it"
    folder.mkdir(parents=True)
    base = {}
    for name in ("one", "two"):
        base[f"backend/test/it/{name}.it-spec.ts"] = "old"
        number = "0001" if name == "one" else "0002"
        (folder / f"{name}.it-spec.ts").write_text(f"it('TC-IT-{number} x')")
    state = _SliceState(before={})
    assert _undo_tests(ctx, state, base, ["TC-IT-0001"])  # type: ignore[arg-type]
    assert (folder / "one.it-spec.ts").read_text() == "old"
    assert "TC-IT-0002" in (folder / "two.it-spec.ts").read_text()
    assert not _undo_tests(ctx, state, base, ["TC-IT-0001"])  # type: ignore[arg-type]
