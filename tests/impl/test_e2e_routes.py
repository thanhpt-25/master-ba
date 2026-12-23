from pathlib import Path

from masterba.impl.design_scope import Route
from masterba.impl.e2e_routes import app_routes, e2e_calls, route_problems
from masterba.impl.stack import STACKS_DIR, load_profile

NEST = load_profile(STACKS_DIR, "nestjs-react")
CONTROLLER = """
@Controller('employees')
export class EmployeeController {
  @Post() create() {}
  @Get(':id') one() {}
}
@Controller('auth')
export class AuthController {
  @Post('login') login() {}
}
"""


def _known(tmp_path: Path) -> set[Route]:
    path = tmp_path / "backend/src/workforce/interface/employee.controller.ts"
    path.parent.mkdir(parents=True)
    path.write_text(CONTROLLER, encoding="utf-8")
    return app_routes(tmp_path, NEST, ["backend/src/workforce/interface/employee.controller.ts"])


def test_the_calls_of_an_e2e_file_are_read_with_their_methods_and_parameters() -> None:
    text = (
        "await api(token, 'POST', '/employees', body);\n"
        "await request.get(`/api/employees/${id}`);\n"
        "await page.goto('/employees');\n"
    )
    calls = e2e_calls(text)
    assert [c[1] for c in calls] == [
        ("POST", ("employees",)),
        ("GET", ("api", "employees", "{}")),
    ]


def test_a_call_to_a_route_the_application_lacks_is_named_with_the_real_routes(
    tmp_path: Path,
) -> None:
    known = _known(tmp_path)
    ok = (
        "api(t, 'POST', '/employees', b); request.get(`/api/employees/${id}`); "
        "api(t, 'POST', '/auth/login')"
    )
    assert route_problems("e2e/tests/a.e2e.ts", ok, known) == []
    bad = route_problems("e2e/tests/a.e2e.ts", "api(t, 'POST', '/auth/users', b)", known)
    assert len(bad) == 1
    assert "POST /auth/users" in bad[0] and "POST /auth/login" in bad[0]
    assert "asked from the coder" in bad[0]


def test_an_application_without_routes_is_not_checked() -> None:
    assert route_problems("a.e2e.ts", "api(t, 'POST', '/anything')", set()) == []


def test_the_route_table_has_method_path_and_roles(tmp_path: Path) -> None:
    from masterba.impl.e2e_routes import route_table

    path = tmp_path / "backend/src/workforce/interface/manager.controller.ts"
    path.parent.mkdir(parents=True)
    path.write_text(
        "@Controller('manager')\n@RequireRoles('HR')\nexport class ManagerController {\n"
        "  @Get('employees')\n  @RequireRoles('DEPARTMENT_MANAGER')\n  list() {}\n"
        "  @Post('note')\n  note() {}\n}\n"
        "@Controller('open')\nexport class OpenController {\n  @Get(':id')\n  one() {}\n}\n",
        encoding="utf-8",
    )
    table = route_table(tmp_path, NEST, ["backend/src/workforce/interface/manager.controller.ts"])
    assert table == [
        "GET /manager/employees (roles: HR, DEPARTMENT_MANAGER)",
        "GET /open/{} (roles: no role named)",
        "POST /manager/note (roles: HR)",
    ]
