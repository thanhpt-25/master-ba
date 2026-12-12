# @trace scaffold:identity
"""Test doubles for the identity ports: no database, no crypto."""

from app.identity.application.ports import TokenClaims
from app.identity.domain.login_id import LoginId
from app.identity.domain.user import User
from app.shared.domain.errors import DomainError


class InMemoryUserRepository:
    def __init__(self) -> None:
        self.users: dict[str, User] = {}

    def find_by_login_id(self, login_id: LoginId) -> User | None:
        return next((u for u in self.users.values() if u.login_id == login_id), None)

    def find_by_id(self, user_id: str) -> User | None:
        return self.users.get(user_id)

    def save(self, user: User) -> None:
        self.users[user.id] = user


class PlainHasher:
    def hash(self, plain: str) -> str:
        return f"hashed:{plain}"

    def verify(self, plain: str, hashed: str) -> bool:
        return hashed == f"hashed:{plain}"


class RecordingIssuer:
    def __init__(self) -> None:
        self.issued: list[TokenClaims] = []

    def issue(self, claims: TokenClaims) -> str:
        self.issued.append(claims)
        return f"token-for-{claims.sub}"

    def read(self, token: str) -> TokenClaims:
        for claims in self.issued:
            if token == f"token-for-{claims.sub}":
                return claims
        raise DomainError("identity.invalid_token", "invalid token")
