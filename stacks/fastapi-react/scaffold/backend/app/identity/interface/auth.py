# @trace scaffold:identity
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.identity.application.ports import TokenClaims, TokenIssuer
from app.shared.domain.errors import DomainError

_bearer = HTTPBearer(auto_error=False)


def token_issuer(request: Request) -> TokenIssuer:
    issuer: TokenIssuer = request.app.state.tokens
    return issuer


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    tokens: Annotated[TokenIssuer, Depends(token_issuer)],
) -> TokenClaims:
    """Every router except the public one depends on this: routes are protected by default."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, headers={"WWW-Authenticate": "Bearer"})
    try:
        return tokens.read(credentials.credentials)
    except DomainError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, headers={"WWW-Authenticate": "Bearer"}
        ) from None


CurrentUser = Annotated[TokenClaims, Depends(current_user)]
