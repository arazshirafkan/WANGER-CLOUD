import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authz import Principal, resolve_principal
from app.config import get_settings
from app.db import get_db
from app.errors import Forbidden, NotFound, Unauthenticated
from app.models import AuthSession, User, utcnow
from app.observability import bind
from app.security.passwords import token_digest

COOKIE = "wanger_session"
CSRF_HEADER = "x-wanger-client"

DB = Annotated[Session, Depends(get_db, scope="function")]


def current_session(request: Request, db: DB) -> AuthSession:
    header = request.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else None
    if not token:
        token = request.cookies.get(COOKIE)
        # Browsers attach cookies to cross-site requests; a custom header proves the call is ours.
        if token and request.method not in ("GET", "HEAD") and CSRF_HEADER not in request.headers:
            raise Forbidden("Missing client header", code="csrf")
    if not token:
        raise Unauthenticated("Sign in to continue")
    session = db.scalar(select(AuthSession).where(AuthSession.token_digest == token_digest(token)))
    if not session or session.expires_at < utcnow():
        raise Unauthenticated("Your session has ended. Sign in again.")
    return session


def current_user(session: Annotated[AuthSession, Depends(current_session, scope="function")], db: DB) -> User:
    user = db.get(User, session.user_id)
    if not user or not user.is_active:
        raise Unauthenticated("This account is not active")
    bind(user_id=user.id)
    return user


CurrentUser = Annotated[User, Depends(current_user, scope="function")]
CurrentSession = Annotated[AuthSession, Depends(current_session, scope="function")]


def current_principal(
    user: CurrentUser, db: DB, x_organization_id: Annotated[uuid.UUID | None, Header()] = None
) -> Principal:
    principal = resolve_principal(db, user, x_organization_id)
    bind(organization_id=principal.organization_id)
    return principal


Me = Annotated[Principal, Depends(current_principal, scope="function")]


def owned(db: Session, principal: Principal, model, entity_id: uuid.UUID, name: str = "Item"):
    """Load a row of the caller's organization. Rows of other tenants look like missing rows."""
    entity = db.scalar(select(model).where(model.id == entity_id, model.organization_id == principal.organization_id))
    if entity is None:
        raise NotFound(f"{name} not found")
    return entity


def session_expiry():
    return utcnow() + timedelta(hours=get_settings().session_ttl_hours)
