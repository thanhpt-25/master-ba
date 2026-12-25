from pathlib import Path

import pytest

from masterba.impl.review import load_checklists
from masterba.impl.stack import STACKS_DIR, load_profile
from masterba.impl.ui_gate import check_ui
from masterba.impl.workspace import workspace_files
from masterba.team.impl_loop import review_rules

NEST = load_profile(STACKS_DIR, "nestjs-react")
KIT = {
    "frontend/src/ui/index.ts": "export {}\n",
    "frontend/src/main.tsx": "import './ui/tokens.css'\nimport './ui/base.css'\n",
}
GOOD = (
    "import { PageTitle, Spinner, Notice, Table } from '../ui'\n"
    "export function ListPage() { api.load(); return <PageTitle>一覧</PageTitle> }\n"
)


def write(root: Path, files: dict[str, str]) -> list[str]:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return sorted(files)


def with_page(root: Path, text: str, name: str = "frontend/src/staff/ListPage.tsx") -> list[str]:
    write(root, KIT)
    return write(root, {name: text})


def test_a_screen_that_uses_the_kit_passes(tmp_path: Path) -> None:
    paths = with_page(tmp_path, GOOD.replace("PageTitle }", "PageTitle, EmptyState }"))
    report = check_ui(tmp_path, NEST, paths)
    assert report.problems == []


@pytest.mark.parametrize(
    ("line", "fragment"),
    [
        ("<div style={{ color: 'red' }}>x</div>", "inline style"),
        ("<table><tr></tr></table>", "raw <table>"),
        ("<button onClick={go}>Go</button>", "raw <button>"),
        ("<input name='a' />", "raw <input>"),
        ("<select name='a'></select>", "raw <select>"),
        ("const c = '#ff0000'", "colour literal"),
    ],
)
def test_each_violation_blocks_with_its_place(tmp_path: Path, line: str, fragment: str) -> None:
    paths = with_page(tmp_path, GOOD + line + "\n")
    report = check_ui(tmp_path, NEST, paths)
    assert len(report.problems) == 1
    assert fragment in report.problems[0]
    assert "ListPage.tsx:3" in report.problems[0]


def test_a_hidden_input_and_a_select_inside_field_are_allowed(tmp_path: Path) -> None:
    text = (
        GOOD + "const f = <Field control={(p) => <select {...p} />} />\n<input type='hidden' />\n"
    )
    assert check_ui(tmp_path, NEST, with_page(tmp_path, text)).problems == []


def test_colours_in_a_css_file_come_from_tokens(tmp_path: Path) -> None:
    write(tmp_path, KIT)
    paths = write(tmp_path, {"frontend/src/staff/staff.css": "a { color: rgb(1, 2, 3); }\n"})
    assert "staff.css:1" in check_ui(tmp_path, NEST, paths).problems[0]
    paths = write(tmp_path, {"frontend/src/staff/staff.css": "a { color: var(--color-text); }\n"})
    assert check_ui(tmp_path, NEST, paths).problems == []


def test_main_must_import_the_stylesheets(tmp_path: Path) -> None:
    paths = with_page(tmp_path, GOOD)
    write(tmp_path, {"frontend/src/main.tsx": "import './ui/tokens.css'\n"})
    problems = check_ui(tmp_path, NEST, paths).problems
    assert len(problems) == 1
    assert "base.css" in problems[0]


def test_screens_without_states_or_kit_only_advise(tmp_path: Path) -> None:
    text = "import { PageTitle } from '../ui'\nexport const A = () => { api.load() }\n"
    report = check_ui(tmp_path, NEST, with_page(tmp_path, text))
    assert report.problems == []
    assert "no Spinner, Notice or EmptyState" in report.advisories[0]
    bare = check_ui(tmp_path, NEST, with_page(tmp_path, "export const A = () => null\n"))
    assert "no part of the design kit" in bare.advisories[0]


def test_nothing_blocks_without_a_kit_or_on_backend_files(tmp_path: Path) -> None:
    paths = write(tmp_path, {"frontend/src/staff/ListPage.tsx": "<table />\n"})
    assert check_ui(tmp_path, NEST, paths).problems == []  # no kit
    write(tmp_path, KIT)
    back = write(tmp_path, {"backend/src/staff/interface/a.ts": "<button />\n"})
    assert check_ui(tmp_path, NEST, back).problems == []
    own = write(tmp_path, {"frontend/src/ui/Button.tsx": "<button />\n"})
    assert check_ui(tmp_path, NEST, own).problems == []
    tests = write(tmp_path, {"frontend/src/staff/List.test.tsx": "<table />\n"})
    assert check_ui(tmp_path, NEST, tests).problems == []


@pytest.mark.parametrize("profile_id", ["nestjs-react", "fastapi-react"])
def test_each_scaffold_passes_the_ui_gate(profile_id: str) -> None:
    profile = load_profile(STACKS_DIR, profile_id)
    scaffold = STACKS_DIR / profile_id / "scaffold"
    assert check_ui(scaffold, profile, workspace_files(scaffold)).problems == []


def test_the_ui_checklist_reaches_the_coder_and_the_reviewer() -> None:
    checklists = load_checklists()
    ids = {c.id for checklist in checklists for c in checklist.checks}
    assert {f"UI-0{n}" for n in range(1, 6)} <= ids

    class Ctx:
        pass

    ctx = Ctx()
    ctx.checklists = checklists  # type: ignore[attr-defined]
    rules = review_rules(ctx)  # type: ignore[arg-type]
    assert "UI-01" in rules
    assert "UI-02" in rules
    assert "UI-03" not in rules


@pytest.mark.parametrize(
    ("column", "named"),
    [
        ("{ key: 'departmentCode', header: '所属部署' }", True),
        (
            "{ key: 'departmentCode', header: '所属部署', render: (row) => row.departmentCode },",
            True,
        ),
        ("{ key: 'positionId', header: '役職', render: (r) => r.positionId ?? '-' }", True),
        ("{ key: 'positionId', header: '役職', render: (row) => row.positionName }", False),
        ("{ key: 'departmentCode', header: '部署コード' }", False),
        ("{ key: 'loginId', header: 'ログインID' }", False),
        ("{ key: 'name', header: '氏名' }", False),
    ],
)
def test_a_column_that_shows_a_bare_code_is_named_to_the_reviewer(
    tmp_path: Path, column: str, named: bool
) -> None:
    """Spec 50 section 2: advisory only, the design may ask for the code."""
    report = check_ui(tmp_path, NEST, with_page(tmp_path, GOOD + f"const C = [\n  {column}\n]\n"))
    assert report.problems == []
    found = [a for a in report.advisories if "UI-07" in a and "ListPage.tsx:4" in a]
    assert len(found) == int(named)
