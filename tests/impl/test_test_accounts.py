from pathlib import Path

from masterba.impl.test_accounts import (
    account_names,
    account_password,
    account_values,
    person_names,
    person_values,
    provisioning_gap,
)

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


def test_one_refusal_behind_most_st_failures_is_a_design_gap() -> None:
    from masterba.impl.stops import reason_of
    from masterba.impl.test_accounts import setup_refusal

    st = [f"TC-ST-{n:04d}" for n in range(1, 15)]
    refused = {tc: "Error: この操作を行う権限がありません (403)" for tc in st[:12]}
    text = setup_refusal(refused, st)
    assert text is not None and "12 of 14 ST cases" in text
    assert reason_of("system: design gap: " + text) == "no_progress"
    mixed = {tc: f"different {n}" for n, tc in enumerate(st[:12])}
    assert setup_refusal(mixed, st) is None
    assert setup_refusal(refused, st[:9]) is None
    assert setup_refusal({tc: "timeout 30000ms" for tc in st[:12]}, st) is None
    assert setup_refusal({st[0]: "403 Forbidden"}, st) is None  # fewer than half fail


def test_a_generated_password_meets_a_password_rule_of_the_design() -> None:
    """Spec 44 10.44: a seed that checks its password must never refuse it by chance."""
    password = account_password()
    assert len(password) == 16 and password != account_password()
    kinds = (str.isupper, str.islower, str.isdigit, lambda c: not c.isalnum())
    assert all(any(kind(c) for c in password) for kind in kinds)


def test_only_a_whole_account_gets_the_settings_of_its_person() -> None:
    """Spec 47 6.15."""
    accounts = ["A_LOGIN_ID", "A_PASSWORD", "B_LOGIN_ID", "B_PASSWORD", "DB_PASSWORD"]
    needed = ["A_NAME", "A_EMAIL", "A_MODE", "B_NAME", "B_NAME_KANA", "DB_NAME", "NAME"]
    names = person_names(accounts, needed)
    assert names == ["A_EMAIL", "A_NAME", "B_NAME", "B_NAME_KANA"]
    values = person_values(names)
    assert values["A_EMAIL"].endswith("@example.com")
    assert len(set(values.values())) == len(names)
