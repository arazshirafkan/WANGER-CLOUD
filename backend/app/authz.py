"""Role-based access control.

An organization role applies to every project unless the project has an explicit membership for the
user. Restricted projects are invisible to anyone without one, except owners and administrators.
Agents never hold these permissions: they have their own, smaller set in ``AGENT_PERMISSIONS``.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import Forbidden, NotFound
from app.models import Membership, Project, ProjectMember, User

VIEW = {"project.read", "workspace.read", "task.read", "agent.read", "usage.read"}
REVIEW = VIEW | {"approval.decide", "task.comment"}
DEVELOP = VIEW | {
    "task.comment",
    "task.write",
    "workspace.write",
    "workspace.exec",
    "project.create",
    "context.write",
    "repository.publish",
    "approval.decide",
}
ADMIN = DEVELOP | {
    "project.manage",
    "agent.manage",
    "repository.connect",
    "member.manage",
    "org.manage",
    "audit.read",
    "workspace.manage",
}
ROLE_PERMISSIONS: dict[str, set[str]] = {
    "owner": ADMIN | {"owner.manage"},
    "admin": ADMIN,
    "developer": DEVELOP,
    "reviewer": REVIEW,
    "viewer": VIEW,
}

AGENT_PERMISSIONS = {"workspace.read", "workspace.write", "workspace.exec"}


@dataclass(frozen=True)
class Principal:
    user: User
    organization_id: uuid.UUID
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role in ("owner", "admin")

    def can(self, permission: str) -> bool:
        return permission in ROLE_PERMISSIONS[self.role]

    def require(self, permission: str) -> None:
        if not self.can(permission):
            raise Forbidden(f"Your role ({self.role}) does not include '{permission}'")


def resolve_principal(db: Session, user: User, organization_id: uuid.UUID | None) -> Principal:
    query = select(Membership).where(Membership.user_id == user.id).order_by(Membership.created_at)
    if organization_id:
        query = query.where(Membership.organization_id == organization_id)
    membership = db.scalars(query).first()
    if not membership:
        raise NotFound("Organization not found")
    return Principal(user, membership.organization_id, membership.role)


def project_role(db: Session, principal: Principal, project: Project) -> str | None:
    if principal.is_admin:
        return principal.role
    override = db.scalar(
        select(ProjectMember.role).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == principal.user.id
        )
    )
    if override:
        return override
    return principal.role if project.visibility == "organization" else None


def require_project(
    db: Session, principal: Principal, project_id: uuid.UUID, permission: str = "project.read"
) -> Project:
    """Load a project the caller may use. Missing, foreign and hidden projects all look the same."""
    project = db.scalar(
        select(Project).where(Project.id == project_id, Project.organization_id == principal.organization_id)
    )
    role = project_role(db, principal, project) if project else None
    if not project or not role:
        raise NotFound("Project not found")
    if permission not in ROLE_PERMISSIONS[role]:
        raise Forbidden(f"Your role in this project ({role}) does not include '{permission}'")
    return project


def visible_projects(principal: Principal):
    """A subquery of project IDs the caller can read, for list endpoints."""
    query = select(Project.id).where(Project.organization_id == principal.organization_id)
    if principal.is_admin:
        return query
    member = select(ProjectMember.project_id).where(ProjectMember.user_id == principal.user.id)
    return query.where((Project.visibility == "organization") | Project.id.in_(member))
