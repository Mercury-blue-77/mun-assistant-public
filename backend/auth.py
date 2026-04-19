from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError, PyJWKClient

from config import get_settings

bearer_scheme = HTTPBearer(auto_error=False)
_jwk_client: PyJWKClient | None = None


@dataclass(slots=True)
class AuthUser:
    id: str
    email: str
    roles: tuple[str, ...]

    @property
    def primary_role(self) -> str:
        return "admin" if "admin" in self.roles else "user"

    @property
    def is_admin(self) -> bool:
        return "admin" in self.roles


def _get_jwk_client() -> PyJWKClient:
    global _jwk_client
    if _jwk_client is None:
        settings = get_settings()
        _jwk_client = PyJWKClient(settings.auth_jwks_url, cache_keys=True)
    return _jwk_client


def _normalize_roles(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        roles = [item.strip() for item in value.split(",") if item.strip()]
        return tuple(roles) or ("user",)
    if isinstance(value, list):
        roles = [str(item).strip() for item in value if str(item).strip()]
        return tuple(roles) or ("user",)
    return ("user",)


def _decode_token_sync(token: str) -> AuthUser:
    settings = get_settings()
    signing_key = _get_jwk_client().get_signing_key_from_jwt(token)
    payload = jwt.decode(
        token,
        signing_key.key,
        algorithms=["EdDSA", "ES256", "RS256"],
        audience=settings.auth_jwt_audience,
        issuer=settings.auth_jwt_issuer,
        options={"require": ["exp", "iat"]},
    )
    user_id = str(payload.get("id", "")).strip()
    email = str(payload.get("email", "")).strip().lower()
    if not user_id or not email:
        raise InvalidTokenError("Token payload is missing required user claims.")
    return AuthUser(id=user_id, email=email, roles=_normalize_roles(payload.get("role")))


async def authenticate_bearer_token(token: str) -> AuthUser:
    try:
        return await asyncio.to_thread(_decode_token_sync, token)
    except InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired bearer token.",
        ) from exc


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> AuthUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    return await authenticate_bearer_token(credentials.credentials)


async def require_admin_user(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role required.",
        )
    return user
