# @trace scaffold:identity
import datetime as dt

import pytest

from app.identity.application.login import LoginResult, LoginService
from app.identity.application.ports import TokenClaims
from app.identity.application.seed_admin import SeedAdminService
from app.identity.infrastructure.bcrypt_hasher import BcryptPasswordHasher
from app.identity.infrastructure.jwt_tokens import JwtTokenIssuer
from app.shared.domain.errors import DomainError
from tests.unit.identity.fakes import InMemoryUserRepository, PlainHasher, RecordingIssuer


@pytest.fixture
def users() -> InMemoryUserRepository:
    return InMemoryUserRepository()


def test_scaffold_login_issues_a_token(users: InMemoryUserRepository) -> None:
    admin = SeedAdminService(users, PlainHasher()).ensure("admin", "correct horse")
    issuer = RecordingIssuer()
    result = LoginService(users, PlainHasher(), issuer).login("ADMIN", "correct horse")
    assert result == LoginResult(access_token=f"token-for-{admin.id}", roles=("admin",))
    assert issuer.issued == [TokenClaims(sub=admin.id, login_id="admin", roles=("admin",))]


@pytest.mark.parametrize(
    ("login_id", "password"), [("admin", "wrong"), ("nobody", "correct horse"), ("x", "pw")]
)
def test_scaffold_login_refuses_with_one_error(
    users: InMemoryUserRepository, login_id: str, password: str
) -> None:
    SeedAdminService(users, PlainHasher()).ensure("admin", "correct horse")
    with pytest.raises(DomainError) as caught:
        LoginService(users, PlainHasher(), RecordingIssuer()).login(login_id, password)
    assert caught.value.code == "identity.invalid_credentials"


def test_scaffold_an_inactive_user_cannot_log_in(users: InMemoryUserRepository) -> None:
    admin = SeedAdminService(users, PlainHasher()).ensure("admin", "pw")
    users.save(admin.deactivate())
    with pytest.raises(DomainError):
        LoginService(users, PlainHasher(), RecordingIssuer()).login("admin", "pw")


def test_scaffold_seeding_twice_keeps_the_first_user(users: InMemoryUserRepository) -> None:
    first = SeedAdminService(users, PlainHasher()).ensure("admin", "pw")
    again = SeedAdminService(users, PlainHasher()).ensure("admin", "other")
    assert again.id == first.id and len(users.users) == 1


def test_scaffold_bcrypt_hashes_and_verifies() -> None:
    hasher = BcryptPasswordHasher(rounds=4)
    hashed = hasher.hash("pw")
    assert hasher.verify("pw", hashed) and not hasher.verify("other", hashed)
    assert not hasher.verify("pw", "not-a-hash")


def test_scaffold_jwt_round_trip_and_expiry() -> None:
    issuer = JwtTokenIssuer("s" * 32)
    claims = TokenClaims(sub="u1", login_id="alice", roles=("admin",))
    assert issuer.read(issuer.issue(claims)) == claims
    expired = JwtTokenIssuer("s" * 32, lifetime=dt.timedelta(seconds=-1))
    with pytest.raises(DomainError):
        issuer.read(expired.issue(claims))
    with pytest.raises(DomainError):
        issuer.read("not-a-jwt")
    with pytest.raises(ValueError, match="at least 32"):
        JwtTokenIssuer("short")
