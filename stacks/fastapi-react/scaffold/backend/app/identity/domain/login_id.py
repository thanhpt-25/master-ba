# @trace scaffold:identity
import re
from dataclasses import dataclass

from app.shared.domain.errors import DomainError

_PATTERN = re.compile(r"^[A-Za-z0-9._@-]{3,64}$")


@dataclass(frozen=True)
class LoginId:
    """Value object: the name a user signs in with. Compared case-insensitively."""

    value: str

    @classmethod
    def of(cls, raw: str) -> "LoginId":
        value = raw.strip().lower()
        if not _PATTERN.fullmatch(value):
            raise DomainError(
                "identity.invalid_login_id", "login id must be 3-64 letters, digits or ._@-"
            )
        return cls(value)
