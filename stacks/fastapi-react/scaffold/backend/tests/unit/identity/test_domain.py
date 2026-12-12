# @trace scaffold:identity
import pytest

from app.identity.domain.login_id import LoginId
from app.identity.domain.user import User
from app.shared.domain.errors import DomainError


def _user(**changes: object) -> User:
    values: dict[str, object] = {
        "id": "u1",
        "login_id": LoginId.of("alice"),
        "password_hash": "h",
        "roles": ("admin",),
    }
    values.update(changes)
    return User(**values)  # type: ignore[arg-type]


def test_scaffold_login_ids_are_normalised_and_compared_by_value() -> None:
    assert LoginId.of("  Alice ").value == "alice"
    assert LoginId.of("alice") == LoginId.of("ALICE")


@pytest.mark.parametrize("raw", ["ab", "has space", "x" * 65, "semi;colon"])
def test_scaffold_bad_login_ids_are_refused(raw: str) -> None:
    with pytest.raises(DomainError):
        LoginId.of(raw)


def test_scaffold_roles_are_unique() -> None:
    user = _user(roles=("admin", "admin", "staff"))
    assert user.roles == ("admin", "staff")
    assert user.has_role("staff") and not user.has_role("auditor")


def test_scaffold_a_user_needs_a_role_and_a_password_hash() -> None:
    with pytest.raises(DomainError, match="at least one role"):
        _user(roles=())
    with pytest.raises(DomainError, match="password hash"):
        _user(password_hash="")


def test_scaffold_deactivate_returns_a_new_user() -> None:
    user = _user()
    assert not user.deactivate().active
    assert user.active
