# @trace scaffold:identity
import uuid

from app.identity.application.ports import PasswordHasher
from app.identity.domain.login_id import LoginId
from app.identity.domain.user import User
from app.identity.domain.user_repository import UserRepository


class SeedAdminService:
    """Use case: make sure the first administrator exists (from the environment at start-up)."""

    def __init__(self, users: UserRepository, hasher: PasswordHasher) -> None:
        self._users = users
        self._hasher = hasher

    def ensure(self, raw_login_id: str, password: str, roles: tuple[str, ...] = ("admin",)) -> User:
        login_id = LoginId.of(raw_login_id)
        existing = self._users.find_by_login_id(login_id)
        if existing is not None:
            return existing
        user = User(
            id=str(uuid.uuid4()),
            login_id=login_id,
            password_hash=self._hasher.hash(password),
            roles=roles,
        )
        self._users.save(user)
        return user
