# @trace scaffold:identity
from typing import Protocol

from app.identity.domain.login_id import LoginId
from app.identity.domain.user import User


class UserRepository(Protocol):
    """Repository of the User aggregate; the implementation lives in infrastructure."""

    def find_by_login_id(self, login_id: LoginId) -> User | None: ...

    def find_by_id(self, user_id: str) -> User | None: ...

    def save(self, user: User) -> None: ...
