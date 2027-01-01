"""API Key & RBAC authentication dependencies for LU4 Black Companion v2."""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import secrets
from typing import Callable, Optional

from fastapi import Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ApiKey, User
from app.db.session import get_db


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def verify_api_key_hash(raw_key: str, expected_hash: str) -> bool:
    """Constant-time verification of an API key against a stored SHA-256 hex digest."""
    actual = hash_api_key(raw_key)
    return hmac.compare_digest(actual, str(expected_hash or ""))


def generate_api_key(prefix: str = "lu4_hud") -> str:
    clean = prefix.strip("_")
    return f"{clean}_{secrets.token_urlsafe(24)}"


@dataclass
class AuthPrincipal:
    user: User
    api_key: ApiKey


def _extract_bearer_token(
    authorization: Optional[str],
    api_key_query: Optional[str] = None,
) -> Optional[str]:
    if authorization:
        parts = authorization.strip().split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()
    if api_key_query and api_key_query.strip():
        return api_key_query.strip()
    return None


def get_current_principal_optional(
    authorization: Optional[str] = Header(default=None),
    token: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> Optional[AuthPrincipal]:
    raw = _extract_bearer_token(authorization, token)
    if not raw:
        return None
    key_h = hash_api_key(raw)
    ak = db.scalar(select(ApiKey).where(ApiKey.key_hash == key_h, ApiKey.revoked_at.is_(None)))
    if ak is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or revoked API key")
    user = db.scalar(select(User).where(User.id == ak.user_id, User.is_active.is_(True)))
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Inactive user account")
    ak.last_used_at = datetime.now(timezone.utc)
    db.commit()
    return AuthPrincipal(user=user, api_key=ak)


def require_principal(
    principal: Optional[AuthPrincipal] = Depends(get_current_principal_optional),
) -> AuthPrincipal:
    if principal is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    return principal


def require_scope(scope: str) -> Callable[[AuthPrincipal], AuthPrincipal]:
    def _dep(principal: AuthPrincipal = Depends(require_principal)) -> AuthPrincipal:
        scopes = principal.api_key.scopes or []
        if "*" in scopes or scope in scopes:
            return principal
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Missing required scope: {scope}",
        )

    return _dep


def require_role(*roles: str) -> Callable[[AuthPrincipal], AuthPrincipal]:
    allowed = set(roles)

    def _dep(principal: AuthPrincipal = Depends(require_principal)) -> AuthPrincipal:
        if principal.user.role in allowed:
            return principal
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Requires role: {', '.join(sorted(allowed))}",
        )

    return _dep
