"""The gate against code beyond the design (spec 45 section 5)."""

from pathlib import Path

import pytest

from masterba.impl import load_profile
from masterba.impl.design_scope import (
    DesignScope,
    check_scope,
    code_routes,
    design_scope,
    segments,
)
from masterba.impl.stack import STACKS_DIR

DESIGN = [
    "DOC-DETAIL_DESIGN-0001#item.4 [api] 勤怠承認API: 連携仕様: POST /api/timesheets/{id}/approve、"
    "認証 JWT",
    "DOC-DETAIL_DESIGN-0001#item.5 [api] 勤怠一覧API: GET /api/timesheets?month=2026-12",
    "ロール: HR_STAFF と DEPT_HEAD が承認できる",
    "TC-IT-0003: GET /api/health が 200 を返す",
]
CONTROLLER = """// @trace DOC-DETAIL_DESIGN-0001#item.4
import { Controller, Get, Post } from '@nestjs/common';

@Controller('timesheets')
export class TimesheetsController {
  @Post(':timesheetId/approve')
  approve() {}

  @Get()
  list() {}
}
"""


def test_paths_compare_by_segment_with_parameters_alike() -> None:
    assert segments("/api/Timesheets/{id}/approve") == ("api", "timesheets", "{}", "approve")
    assert segments(":id") == segments("<int:id>") == ("{}",)


def test_the_documents_name_routes_and_roles() -> None:
    scope = design_scope(DESIGN)
    assert ("POST", ("api", "timesheets", "{}", "approve")) in scope.routes
    assert ("GET", ("api", "timesheets")) in scope.routes
    assert scope.roles == {"HR_STAFF", "DEPT_HEAD"}


def test_nest_and_fastapi_routes_are_read_with_their_prefix() -> None:
    assert code_routes("backend/src/a/interface/t.controller.ts", CONTROLLER) == {
        ("POST", ("timesheets", "{}", "approve")),
        ("GET", ("timesheets",)),
    }
    python = (
        'router = APIRouter(prefix="/timesheets", tags=["t"])\n\n'
        '@router.delete("/{timesheet_id}")\ndef remove(): ...\n'
    )
    assert code_routes("backend/app/t/interface/api.py", python) == {
        ("DELETE", ("timesheets", "{}"))
    }


def _write(root: Path, path: str, text: str) -> None:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(text, encoding="utf-8")


PATH = "backend/src/timesheets/interface/timesheets.controller.ts"


def test_a_route_the_design_names_passes_under_a_global_prefix(tmp_path: Path) -> None:
    profile = load_profile(STACKS_DIR, "nestjs-react")
    _write(tmp_path, PATH, CONTROLLER)
    report = check_scope(tmp_path, profile, [PATH], {}, design_scope(DESIGN))
    assert report.passed, report.problems


def test_a_route_and_a_role_nobody_named_are_refused(tmp_path: Path) -> None:
    profile = load_profile(STACKS_DIR, "nestjs-react")
    extra = CONTROLLER.replace(
        "  @Get()\n",
        "  @Delete(':id')\n  remove() {}\n\n  @Get()\n",
    ).replace("list() {}", "list() { return this.roles.has(user, ['HR_STAFF', 'SUPER_ADMIN']); }")
    _write(tmp_path, PATH, extra)
    report = check_scope(tmp_path, profile, [PATH], {PATH: CONTROLLER}, design_scope(DESIGN))
    assert len(report.problems) == 2
    assert "DELETE /timesheets/{}" in report.problems[0]
    assert "role SUPER_ADMIN" in report.problems[1]


def test_only_what_the_change_adds_is_checked(tmp_path: Path) -> None:
    profile = load_profile(STACKS_DIR, "nestjs-react")
    old = CONTROLLER.replace("@Get()", "@Get('legacy')")
    _write(tmp_path, PATH, old + "\n// a comment\n")
    report = check_scope(tmp_path, profile, [PATH], {PATH: old}, design_scope(DESIGN))
    assert report.passed


@pytest.mark.parametrize(
    "path",
    [
        "backend/test/it/timesheets.it-spec.ts",
        "frontend/src/timesheets/TimesheetsPage.tsx",
    ],
)
def test_tests_and_the_frontend_are_not_checked(tmp_path: Path, path: str) -> None:
    profile = load_profile(STACKS_DIR, "nestjs-react")
    _write(tmp_path, path, "@Controller('x')\nclass A { @Delete('y') z() {} }\n")
    assert check_scope(tmp_path, profile, [path], {}, design_scope(DESIGN)).passed


def test_documents_without_routes_or_roles_only_advise(tmp_path: Path) -> None:
    profile = load_profile(STACKS_DIR, "nestjs-react")
    text = CONTROLLER.replace("list() {}", "list() { if (role === 'SUPER_ADMIN') {} }")
    _write(tmp_path, PATH, text)
    report = check_scope(tmp_path, profile, [PATH], {}, DesignScope())
    assert report.passed
    assert len(report.advisories) == 2


def test_the_routes_of_both_scaffolds_are_read() -> None:
    """The scaffolds' own routes (login, me, health) exist before any change of the coder."""
    for stack in ("nestjs-react", "fastapi-react"):
        root = STACKS_DIR / stack / "scaffold" / "backend"
        found = set()
        for file in root.rglob("*"):
            if file.suffix in (".ts", ".py") and "node_modules" not in file.parts:
                found |= code_routes(file.name, file.read_text(encoding="utf-8"))
        assert ("POST", ("auth", "login")) in found and ("GET", ("health",)) in found, stack


def test_error_codes_next_to_role_words_are_not_roles(tmp_path: Path) -> None:
    """Spec 44 10.33: FORBIDDEN and USER_ROLE_GRANT_FORBIDDEN are answers, not roles."""
    profile = load_profile(STACKS_DIR, "nestjs-react")
    extra = CONTROLLER.replace(
        "list() {}",
        "list() { throw new ForbiddenException("
        "{ code: 'FORBIDDEN', role: 'USER_ROLE_GRANT_FORBIDDEN' }); }",
    )
    _write(tmp_path, PATH, extra)
    report = check_scope(tmp_path, profile, [PATH], {PATH: CONTROLLER}, design_scope(DESIGN))
    assert report.passed, report.problems


def test_error_codes_with_an_error_prefix_are_not_roles(tmp_path: Path) -> None:
    """Spec 44 10.45: INVALID_STORED_USER_ROLE is an answer; SYSTEM_ADMIN still needs a name."""
    profile = load_profile(STACKS_DIR, "nestjs-react")
    codes = (
        "{ code: 'INVALID_STORED_USER_ROLE', role: 'UNKNOWN_ROLE', x: 'MISSING_ROLE_ASSIGNMENT' }"
    )
    extra = CONTROLLER.replace("list() {}", f"list() {{ throw new BadRequestException({codes}); }}")
    _write(tmp_path, PATH, extra)
    report = check_scope(tmp_path, profile, [PATH], {PATH: CONTROLLER}, design_scope(DESIGN))
    assert report.passed, report.problems
    named = CONTROLLER.replace("list() {}", "list() { return { role: 'SYSTEM_ADMIN' }; }")
    _write(tmp_path, PATH, named)
    report = check_scope(tmp_path, profile, [PATH], {PATH: CONTROLLER}, design_scope(DESIGN))
    assert not report.passed


# RUN-0025 (2026-12-24): one DR named the only path of all documents, an `api` item says its path
# is not decided, and the code has the routes of the business functions.
OPEN_DESIGN = [
    "DOC-DETAIL_DESIGN-0001#item.10 [module] 従業員登録: 従業員の登録、変更、退職を扱う",
    "DOC-DETAIL_DESIGN-0001#item.23 [api] 従業員番号参照API: パスの具体値は未確定である",
    "POST /auth/usersは認証済みのシステム管理者だけが利用できる利用者作成APIである",
]


@pytest.mark.parametrize("apis", [OPEN_DESIGN[1:2], []])
def test_a_design_that_leaves_paths_open_does_not_refuse_them(
    tmp_path: Path, apis: list[str]
) -> None:
    profile = load_profile(STACKS_DIR, "nestjs-react")
    employees = CONTROLLER.replace("timesheets", "employees")
    _write(tmp_path, PATH, employees)
    scope = design_scope(OPEN_DESIGN, apis)
    report = check_scope(tmp_path, profile, [PATH], {}, scope)
    assert report.passed, report.problems
    assert "POST /employees/{}/approve" in report.advisories[0]
    # another path of the resource the documents name is still beyond the design
    _write(tmp_path, PATH, CONTROLLER.replace("'timesheets'", "'api/v1/auth'"))
    report = check_scope(tmp_path, profile, [PATH], {}, scope)
    assert len(report.problems) == 2


def test_a_design_whose_apis_all_name_a_path_is_settled(tmp_path: Path) -> None:
    profile = load_profile(STACKS_DIR, "nestjs-react")
    _write(tmp_path, PATH, CONTROLLER.replace("timesheets", "employees"))
    scope = design_scope(DESIGN, DESIGN[:2])
    assert len(check_scope(tmp_path, profile, [PATH], {}, scope).problems) == 2


def test_a_role_in_another_case_is_told_the_spelling_of_the_design(tmp_path: Path) -> None:
    """Spec 45 section 5: `'ADMIN'` for the design's `admin` cost two calls in a live run."""
    profile = load_profile(STACKS_DIR, "nestjs-react")
    scope = design_scope([*DESIGN, "利用者のロールは admin（管理者）と staff（担当者）である"])
    _write(tmp_path, PATH, CONTROLLER.replace("list() {}", "list() { return { role: 'ADMIN' }; }"))
    report = check_scope(tmp_path, profile, [PATH], {PATH: CONTROLLER}, scope)
    assert len(report.problems) == 1 and "as `admin`" in report.problems[0]
    _write(tmp_path, PATH, CONTROLLER.replace("list() {}", "list() { return { role: 'admin' }; }"))
    assert check_scope(tmp_path, profile, [PATH], {PATH: CONTROLLER}, scope).passed
