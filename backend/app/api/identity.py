import uuid
from datetime import timedelta

from fastapi import APIRouter, Request, Response
from sqlalchemy import delete, func, select

from app.api import schemas as s
from app.api.deps import COOKIE, DB, CurrentSession, CurrentUser, Me, session_expiry
from app.api.ratelimit import client_ip, limiter
from app.audit import audit
from app.authz import ROLE_PERMISSIONS
from app.config import get_settings
from app.errors import AppError, Conflict, Forbidden, NotFound, Unauthenticated
from app.models import (
    AuditLog,
    AuthSession,
    Invitation,
    Membership,
    Notification,
    Organization,
    Project,
    ProjectMember,
    User,
    utcnow,
)
from app.security.passwords import hash_password, new_token, token_digest, verify_password

router = APIRouter()


def _me(db, user: User) -> s.MeOut:
    rows = db.scalars(select(Membership).where(Membership.user_id == user.id).order_by(Membership.created_at)).all()
    return s.MeOut(
        user=s.UserOut.model_validate(user),
        memberships=[
            s.MembershipOut(
                organization_id=m.organization_id,
                organization_name=m.organization.name,
                role=m.role,
                permissions=sorted(ROLE_PERMISSIONS[m.role]),
            )
            for m in rows
        ],
    )


def _open_session(db, user: User, request: Request, response: Response, as_token: bool) -> s.SessionOut:
    token, digest = new_token()
    settings = get_settings()
    db.add(
        AuthSession(
            user_id=user.id,
            token_digest=digest,
            expires_at=session_expiry(),
            user_agent=request.headers.get("user-agent", "")[:300],
        )
    )
    db.flush()
    if as_token:
        return s.SessionOut(me=_me(db, user), token=token)
    response.set_cookie(
        COOKIE,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.environment == "production",
        samesite="strict",
        path="/api",
    )
    return s.SessionOut(me=_me(db, user))


@router.get("/auth/config")
def auth_config(db: DB):
    """What the sign-in page needs to know. Whether any account exists is visible by design."""
    first = db.scalar(select(User.id).limit(1)) is None
    mode = get_settings().registration_mode
    return {"needs_first_account": first and mode != "closed", "open_registration": mode == "open"}


@router.post("/auth/register", status_code=201)
def register(body: s.RegisterIn, request: Request, response: Response, db: DB) -> s.SessionOut:
    limiter.hit(f"login:{client_ip(request)}", get_settings().login_rate_limit_per_minute)
    mode = get_settings().registration_mode
    db.execute(select(func.pg_advisory_xact_lock(func.hashtext("register"))))
    invitation = None
    if body.invitation:
        invitation = db.scalar(
            select(Invitation).where(Invitation.token_digest == token_digest(body.invitation)).with_for_update()
        )
        if (
            not invitation
            or invitation.accepted_at
            or invitation.expires_at < utcnow()
            or invitation.email != body.email
        ):
            raise AppError("This invitation is not valid for this email address", code="invalid_invitation")
    elif mode == "closed" or (mode == "bootstrap" and db.scalar(select(User.id).limit(1))):
        raise Forbidden("Registration needs an invitation", code="registration_closed")
    if db.scalar(select(User.id).where(User.email == body.email)):
        raise Conflict("An account with this email already exists", code="email_taken")
    user = User(email=body.email, display_name=body.display_name, password_hash=hash_password(body.password))
    db.add(user)
    if invitation:
        org_id, role = invitation.organization_id, invitation.role
        invitation.accepted_at = utcnow()
    else:
        org = Organization(name=body.organization_name or body.display_name)
        db.add(org)
        db.flush()
        org_id, role = org.id, "owner"
    db.flush()
    db.add(Membership(organization_id=org_id, user_id=user.id, role=role))
    db.flush()
    audit(db, "user.register", org_id=org_id, actor_id=user.id, target=user, role=role)
    return _open_session(db, user, request, response, as_token=False)


@router.post("/auth/login")
def login(body: s.LoginIn, request: Request, response: Response, db: DB) -> s.SessionOut:
    limit = get_settings().login_rate_limit_per_minute
    limiter.hit(f"login:{client_ip(request)}", limit)
    limiter.hit(f"login:{body.email}", limit)
    user = db.scalar(select(User).where(User.email == body.email))
    if not verify_password(body.password, user.password_hash if user else None) or not user or not user.is_active:
        raise Unauthenticated("Email or password is incorrect", code="invalid_credentials")
    audit(db, "user.login", org_id=None, actor_id=user.id, target=user)
    return _open_session(db, user, request, response, body.token)


@router.post("/auth/logout", status_code=204)
def logout(session: CurrentSession, response: Response, db: DB) -> None:
    db.delete(session)
    response.delete_cookie(COOKIE, path="/api")


@router.get("/auth/me")
def me(user: CurrentUser, db: DB) -> s.MeOut:
    return _me(db, user)


@router.patch("/auth/me")
def update_me(body: s.MeUpdate, user: CurrentUser, db: DB) -> s.MeOut:
    for key, value in body.model_dump(exclude_none=True).items():
        setattr(user, key, value)
    db.flush()
    return _me(db, user)


@router.post("/auth/password", status_code=204)
def change_password(body: s.PasswordIn, user: CurrentUser, session: CurrentSession, db: DB) -> None:
    limiter.hit(f"password:{user.id}", get_settings().login_rate_limit_per_minute)
    if not verify_password(body.current_password, user.password_hash):
        raise AppError("The current password is incorrect", code="invalid_credentials")
    user.password_hash = hash_password(body.new_password)
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id, AuthSession.id != session.id))
    audit(db, "user.password_change", org_id=None, actor_id=user.id, target=user)


# --- Organization ---------------------------------------------------------------------------------


@router.get("/organization")
def get_organization(me: Me, db: DB):
    org = db.get_one(Organization, me.organization_id)
    return {
        "id": org.id,
        "name": org.name,
        "require_independent_approval": bool(org.settings.get("require_independent_approval")),
    }


@router.patch("/organization")
def update_organization(body: s.OrgUpdate, me: Me, db: DB):
    me.require("org.manage")
    org = db.get_one(Organization, me.organization_id)
    if body.name:
        org.name = body.name
    if body.require_independent_approval is not None:
        org.settings = {**org.settings, "require_independent_approval": body.require_independent_approval}
    audit(
        db,
        "organization.update",
        org_id=org.id,
        actor_id=me.user.id,
        target=org,
        **body.model_dump(exclude_none=True),
    )
    db.flush()
    return get_organization(me, db)


@router.get("/organization/members")
def members(me: Me, db: DB) -> list[s.MemberOut]:
    rows = db.scalars(select(Membership).where(Membership.organization_id == me.organization_id)).all()
    return [
        s.MemberOut(user_id=m.user_id, display_name=m.user.display_name, email=m.user.email, role=m.role) for m in rows
    ]


@router.post("/organization/invitations", status_code=201)
def invite(body: s.InviteIn, me: Me, db: DB):
    """The link is shown once. No email is sent: that needs a mail provider."""
    me.require("member.manage")
    if db.scalar(select(User.id).where(User.email == body.email)):
        raise Conflict("This person already has an account", code="email_taken")
    token, digest = new_token()
    invitation = Invitation(
        organization_id=me.organization_id,
        email=body.email,
        role=body.role,
        token_digest=digest,
        expires_at=utcnow() + timedelta(days=7),
    )
    db.add(invitation)
    db.flush()
    audit(db, "member.invite", org_id=me.organization_id, actor_id=me.user.id, target=invitation, role=body.role)
    return {"token": token, "email": body.email, "expires_at": invitation.expires_at}


def _membership(db, me: Me, user_id: uuid.UUID) -> Membership:
    """Lock every owner row too, so two owners cannot demote each other at the same time."""
    rows = db.scalars(
        select(Membership).where(Membership.organization_id == me.organization_id).with_for_update()
    ).all()
    target = next((m for m in rows if m.user_id == user_id), None)
    if not target:
        raise NotFound("Member not found")
    if target.role == "owner":
        me.require("owner.manage")
        if sum(m.role == "owner" for m in rows) == 1:
            raise Conflict("An organization needs at least one owner", code="last_owner")
    return target


@router.patch("/organization/members/{user_id}", status_code=204)
def change_role(user_id: uuid.UUID, body: s.RoleIn, me: Me, db: DB) -> None:
    me.require("member.manage")
    if body.role == "owner":
        me.require("owner.manage")
    target = _membership(db, me, user_id)
    audit(
        db,
        "member.role",
        org_id=me.organization_id,
        actor_id=me.user.id,
        target=target,
        old=target.role,
        new=body.role,
    )
    target.role = body.role


@router.delete("/organization/members/{user_id}", status_code=204)
def remove_member(user_id: uuid.UUID, me: Me, db: DB) -> None:
    me.require("member.manage")
    target = _membership(db, me, user_id)
    projects = select(Project.id).where(Project.organization_id == me.organization_id)
    db.execute(delete(ProjectMember).where(ProjectMember.user_id == user_id, ProjectMember.project_id.in_(projects)))
    audit(db, "member.remove", org_id=me.organization_id, actor_id=me.user.id, target=target)
    db.delete(target)


@router.get("/audit")
def audit_log(me: Me, db: DB, before: int | None = None) -> list[s.AuditOut]:
    me.require("audit.read")
    query = select(AuditLog).where(AuditLog.organization_id == me.organization_id)
    if before:
        query = query.where(AuditLog.id < before)
    return [s.AuditOut.model_validate(r) for r in db.scalars(query.order_by(AuditLog.id.desc()).limit(100))]


@router.get("/notifications")
def notifications(me: Me, db: DB) -> list[s.NotificationOut]:
    rows = db.scalars(
        select(Notification)
        .where(Notification.user_id == me.user.id, Notification.organization_id == me.organization_id)
        .order_by(Notification.created_at.desc())
        .limit(50)
    )
    return [s.NotificationOut.model_validate(r) for r in rows]


@router.post("/notifications/read", status_code=204)
def mark_read(me: Me, db: DB) -> None:
    for row in db.scalars(
        select(Notification).where(
            Notification.user_id == me.user.id,
            Notification.organization_id == me.organization_id,
            Notification.read_at.is_(None),
        )
    ):
        row.read_at = utcnow()
