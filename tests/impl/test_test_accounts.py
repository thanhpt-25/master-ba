from pathlib import Path

from masterba.impl.test_accounts import account_names, account_values, provisioning_gap

TABLE = ["GET /a (roles: ADMIN)", "GET /b (roles: EMPLOYEE, MANAGER)"]


def test_names_read_from_source_not_from_e2e(tmp_path: Path) -> None:
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend/seed.ts").write_text("const id = process.env.EMPLOYEE_LOGIN_ID;")
    (tmp_path / "e2e").mkdir()
    (tmp_path / "e2e/x.ts").write_text("process.env.OTHER_PASSWORD")
    found = account_names(tmp_path, ["backend/seed.ts", "e2e/x.ts"])
    assert found == ["EMPLOYEE_LOGIN_ID"]


def test_values_shape() -> None:
    values = account_values(["EMPLOYEE_LOGIN_ID", "EMPLOYEE_PASSWORD"])
    assert values["EMPLOYEE_LOGIN_ID"].startswith("u")
    assert len(values["EMPLOYEE_PASSWORD"]) >= 16


def test_gap_with_two_roles_and_no_way() -> None:
    reason = provisioning_gap(TABLE, [])
    assert reason and "EMPLOYEE" in reason and "<ROLE>_LOGIN_ID" in reason


def test_no_gap_when_account_route_key_or_one_role() -> None:
    assert provisioning_gap([*TABLE, "POST /auth/users (roles: ADMIN)"], []) is None
    assert provisioning_gap(TABLE, ["EMPLOYEE_LOGIN_ID"]) is None
    assert provisioning_gap(["GET /a (roles: ADMIN)"], []) is None
