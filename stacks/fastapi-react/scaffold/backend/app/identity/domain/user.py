# @trace scaffold:identity
from dataclasses import dataclass, replace

from app.identity.domain.login_id import LoginId
from app.shared.domain.errors import DomainError


@dataclass(frozen=True)
class User:
    """Aggregate root of the identity context. Invariant: a user always has at least one role."""

    id: str
    login_id: LoginId
    password_hash: str
    roles: tuple[str, ...]
    active: bool = True

    def __post_init__(self) -> None:
        if not self.roles:
            raise DomainError("identity.no_role", "a user needs at least one role")
        if not self.password_hash:
            raise DomainError("identity.no_password", "a user needs a password hash")
        object.__setattr__(self, "roles", tuple(dict.fromkeys(self.roles)))

    def has_role(self, role: str) -> bool:
        return role in self.roles

    def deactivate(self) -> "User":
        return replace(self, active=False)
