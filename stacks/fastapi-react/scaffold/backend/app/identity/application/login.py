# @trace scaffold:identity
from dataclasses import dataclass

from app.identity.application.ports import PasswordHasher, TokenClaims, TokenIssuer
from app.identity.domain.login_id import LoginId
from app.identity.domain.user_repository import UserRepository
from app.shared.domain.errors import DomainError


@dataclass(frozen=True)
class LoginResult:
    access_token: str
    roles: tuple[str, ...]


class LoginService:
    """Use case: sign in with a login id and a password. One error for every failure."""

    def __init__(self, users: UserRepository, hasher: PasswordHasher, tokens: TokenIssuer) -> None:
        self._users = users
        self._hasher = hasher
        self._tokens = tokens

    def login(self, raw_login_id: str, password: str) -> LoginResult:
        invalid = DomainError("identity.invalid_credentials", "invalid login id or password")
        try:
            login_id = LoginId.of(raw_login_id)
        except DomainError:
            raise invalid from None
        user = self._users.find_by_login_id(login_id)
        if user is None or not user.active or not self._hasher.verify(password, user.password_hash):
            raise invalid
        token = self._tokens.issue(
            TokenClaims(sub=user.id, login_id=user.login_id.value, roles=user.roles)
        )
        return LoginResult(access_token=token, roles=user.roles)
