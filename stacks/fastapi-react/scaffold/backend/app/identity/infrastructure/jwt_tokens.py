# @trace scaffold:identity
import datetime as dt

import jwt

from app.identity.application.ports import TokenClaims
from app.shared.domain.errors import DomainError


class JwtTokenIssuer:
    """HS256 tokens valid for one hour by default."""

    def __init__(self, secret: str, lifetime: dt.timedelta = dt.timedelta(hours=1)) -> None:
        if len(secret) < 32:
            raise ValueError("JWT_SECRET must be set to at least 32 characters")
        self._secret = secret
        self._lifetime = lifetime

    def issue(self, claims: TokenClaims) -> str:
        now = dt.datetime.now(dt.UTC)
        payload = {
            "sub": claims.sub,
            "loginId": claims.login_id,
            "roles": list(claims.roles),
            "iat": now,
            "exp": now + self._lifetime,
        }
        return jwt.encode(payload, self._secret, algorithm="HS256")

    def read(self, token: str) -> TokenClaims:
        try:
            data = jwt.decode(token, self._secret, algorithms=["HS256"])
        except jwt.PyJWTError as error:
            raise DomainError("identity.invalid_token", "invalid or expired token") from error
        return TokenClaims(sub=data["sub"], login_id=data["loginId"], roles=tuple(data["roles"]))
