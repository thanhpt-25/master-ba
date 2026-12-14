# @trace scaffold:identity
from dataclasses import dataclass
from typing import Protocol


class PasswordHasher(Protocol):
    def hash(self, plain: str) -> str: ...

    def verify(self, plain: str, hashed: str) -> bool: ...


@dataclass(frozen=True)
class TokenClaims:
    sub: str
    login_id: str
    roles: tuple[str, ...]


class TokenIssuer(Protocol):
    def issue(self, claims: TokenClaims) -> str: ...

    def read(self, token: str) -> TokenClaims: ...
