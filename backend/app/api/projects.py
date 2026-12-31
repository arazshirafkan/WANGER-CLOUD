import hashlib
import hmac
import json
import secrets
import uuid

from fastapi import APIRouter, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.api import schemas as s
from app.api.deps import DB, Me, owned
from app.audit import audit
from app.authz import require_project, visible_projects
from app.errors import AppError, Conflict, NotFound, Unauthenticated
from app.github.base import validate_branch, validate_full_name
from app.models import (
    Membership,
    Project,
    ProjectContext,
    ProjectMember,
    Repository,
    RepositoryConnection,
    Task,
    WebhookDelivery,
    utcnow,
)
from app.security.redaction import contains_secret
from app.services import credentials
from app.services.repositories import client_for, make_client

router = APIRouter()


# --- Projects -------------------------------------------------------------------------------------


@router.get("/projects")
def list_projects(me: Me, db: DB) -> list[s.ProjectOut]:
    query = select(Project).where(Project.id.in_(visible_projects(me)), Project.archived_at.is_(None))
    return [s.ProjectOut.model_validate(p) for p in db.scalars(query.order_by(Project.name))]


def _name_free(db, me, name: str, exclude: uuid.UUID | None = None) -> None:
    query = select(Project.id).where(Project.organization_id == me.organization_id, Project.name == name)
    if (found := db.scalar(query)) and found != exclude:
        raise Conflict("A project with this name already exists", code="name_taken")


@router.post("/projects", status_code=201)
def create_project(body: s.ProjectIn, me: Me, db: DB) -> s.ProjectOut:
    me.require("project.create")
    _name_free(db, me, body.name)
    if body.allow_external_agents:
        me.require("project.manage")
    data = body.model_dump()
    if body.repository_id:
        repository = owned(db, me, Repository, body.repository_id, "Repository")
        data["branch"] = body.branch or repository.default_branch
    data["branch"] = validate_branch(data["branch"] or "main")
    project = Project(organization_id=me.organization_id, created_by=me.user.id, **data)
    db.add(project)
    db.flush()
    db.add(ProjectContext(organization_id=me.organization_id, project_id=project.id))
    if body.visibility == "restricted" and not me.is_admin:
        db.add(ProjectMember(project_id=project.id, user_id=me.user.id, role=me.role))
    audit(db, "project.create", org_id=me.organization_id, actor_id=me.user.id, target=project, name=body.name)
    db.flush()
    return s.ProjectOut.model_validate(project)


@router.get("/projects/{project_id}")
def get_project(project_id: uuid.UUID, me: Me, db: DB) -> s.ProjectOut:
    return s.ProjectOut.model_validate(require_project(db, me, project_id))


@router.patch("/projects/{project_id}")
def update_project(project_id: uuid.UUID, body: s.ProjectUpdate, me: Me, db: DB) -> s.ProjectOut:
    project = require_project(db, me, project_id, "project.manage")
    changes = body.model_dump(exclude_unset=True)
    if name := changes.get("name"):
        _name_free(db, me, name, project.id)
    if changes.get("repository_id"):
        owned(db, me, Repository, changes["repository_id"], "Repository")
    if branch := changes.get("branch"):
        validate_branch(branch)
    for key, value in changes.items():
        if value is not None or key == "repository_id":
            setattr(project, key, value)
    audit(
        db,
        "project.update",
        org_id=me.organization_id,
        actor_id=me.user.id,
        target=project,
        fields=sorted(changes),
    )
    db.flush()
    db.refresh(project)
    return s.ProjectOut.model_validate(project)


@router.post("/projects/{project_id}/archive", status_code=204)
def archive_project(project_id: uuid.UUID, me: Me, db: DB) -> None:
    from app.states import ACTIVE_TASK

    project = require_project(db, me, project_id, "project.manage")
    if db.scalar(select(Task.id).where(Task.project_id == project.id, Task.status.in_(ACTIVE_TASK)).limit(1)):
        raise Conflict("Finish or cancel active tasks first", code="project_in_use")
    project.archived_at = utcnow()
    audit(db, "project.archive", org_id=me.organization_id, actor_id=me.user.id, target=project)


@router.get("/projects/{project_id}/members")
def project_members(project_id: uuid.UUID, me: Me, db: DB) -> list[s.MemberOut]:
    project = require_project(db, me, project_id)
    rows = db.scalars(select(ProjectMember).where(ProjectMember.project_id == project.id)).all()
    return [
        s.MemberOut(user_id=m.user_id, display_name=m.user.display_name, email=m.user.email, role=m.role) for m in rows
    ]


@router.put("/projects/{project_id}/members", status_code=204)
def set_project_member(project_id: uuid.UUID, body: s.ProjectMemberIn, me: Me, db: DB) -> None:
    project = require_project(db, me, project_id, "project.manage")
    if body.role in ("owner", "admin") and not me.is_admin:
        raise AppError("Only organization administrators can grant this role", code="forbidden")
    in_org = select(Membership.id).where(
        Membership.organization_id == me.organization_id, Membership.user_id == body.user_id
    )
    if not db.scalar(in_org):
        raise NotFound("Member not found")
    statement = insert(ProjectMember).values(id=uuid.uuid4(), project_id=project.id, **body.model_dump())
    db.execute(statement.on_conflict_do_update(index_elements=["project_id", "user_id"], set_={"role": body.role}))
    audit(
        db,
        "project.member",
        org_id=me.organization_id,
        actor_id=me.user.id,
        target=project,
        **body.model_dump(mode="json"),
    )


@router.delete("/projects/{project_id}/members/{user_id}", status_code=204)
def remove_project_member(project_id: uuid.UUID, user_id: uuid.UUID, me: Me, db: DB) -> None:
    project = require_project(db, me, project_id, "project.manage")
    row = db.scalar(
        select(ProjectMember).where(ProjectMember.project_id == project.id, ProjectMember.user_id == user_id)
    )
    if row:
        db.delete(row)
        audit(
            db,
            "project.member_remove",
            org_id=me.organization_id,
            actor_id=me.user.id,
            target=project,
            user=str(user_id),
        )


# --- Context --------------------------------------------------------------------------------------


def _context(db, project: Project) -> ProjectContext:
    return db.scalars(select(ProjectContext).where(ProjectContext.project_id == project.id)).one()


@router.get("/projects/{project_id}/context")
def get_context(project_id: uuid.UUID, me: Me, db: DB) -> s.ContextOut:
    return s.ContextOut.model_validate(_context(db, require_project(db, me, project_id)))


@router.patch("/projects/{project_id}/context")
def update_context(project_id: uuid.UUID, body: s.ContextIn, me: Me, db: DB) -> s.ContextOut:
    context = _context(db, require_project(db, me, project_id, "context.write"))
    changes = body.model_dump(exclude_none=True)
    if contains_secret(json.dumps(changes)):
        raise AppError("Project context is shared with agents and cannot hold secrets", code="secret_rejected")
    for key, value in changes.items():
        setattr(context, key, value)
    db.flush()
    return s.ContextOut.model_validate(context)


@router.delete("/projects/{project_id}/context/history", status_code=204)
def clear_history(project_id: uuid.UUID, me: Me, db: DB) -> None:
    project = require_project(db, me, project_id, "project.manage")
    _context(db, project).history = []
    audit(db, "context.clear_history", org_id=me.organization_id, actor_id=me.user.id, target=project)


@router.get("/projects/{project_id}/export")
def export_project(project_id: uuid.UUID, me: Me, db: DB):
    """Portable project state. Contains no source code and no credentials."""
    project = require_project(db, me, project_id)
    tasks = db.scalars(select(Task).where(Task.project_id == project.id).order_by(Task.created_at)).all()
    return {
        "format": "wanger-cloud.project/1",
        "exported_at": utcnow(),
        "project": s.ProjectOut.model_validate(project),
        "context": s.ContextOut.model_validate(_context(db, project)),
        "tasks": [
            {
                "title": t.title,
                "description": t.description,
                "workflow": t.workflow,
                "status": t.status,
                "status_reason": t.status_reason,
                "created_at": t.created_at,
            }
            for t in tasks
        ],
    }


# --- Repository connections -----------------------------------------------------------------------


@router.get("/repositories/connections")
def list_connections(me: Me, db: DB) -> list[s.ConnectionOut]:
    rows = db.scalars(
        select(RepositoryConnection)
        .where(RepositoryConnection.organization_id == me.organization_id)
        .order_by(RepositoryConnection.created_at)
    )
    return [s.ConnectionOut.model_validate(r) for r in rows]


@router.post("/repositories/connections", status_code=201)
def connect(body: s.ConnectionIn, me: Me, db: DB) -> s.ConnectionOut:
    """Verify the credential with the provider before storing it."""
    me.require("repository.connect")
    if body.provider == "github" and not body.token:
        raise AppError("A GitHub token is required", code="token_required")
    login = make_client(body.provider, me.organization_id, body.token).login()
    connection = RepositoryConnection(
        organization_id=me.organization_id,
        provider=body.provider,
        account_login=login,
        allow_push=body.allow_push,
        last_checked_at=utcnow(),
    )
    if body.token:
        label = f"GitHub token for {login}"
        connection.credential_id = credentials.store(db, me.organization_id, "github_token", label, body.token).id
    db.add(connection)
    db.flush()
    audit(
        db,
        "repository.connect",
        org_id=me.organization_id,
        actor_id=me.user.id,
        target=connection,
        provider=body.provider,
        account=login,
        allow_push=body.allow_push,
    )
    return s.ConnectionOut.model_validate(connection)


@router.patch("/repositories/connections/{connection_id}")
def update_connection(connection_id: uuid.UUID, body: s.ConnectionUpdate, me: Me, db: DB) -> s.ConnectionOut:
    me.require("repository.connect")
    connection = owned(db, me, RepositoryConnection, connection_id, "Connection")
    connection.allow_push = body.allow_push
    audit(
        db,
        "repository.permission",
        org_id=me.organization_id,
        actor_id=me.user.id,
        target=connection,
        allow_push=body.allow_push,
    )
    db.flush()
    return s.ConnectionOut.model_validate(connection)


@router.delete("/repositories/connections/{connection_id}", status_code=204)
def revoke_connection(connection_id: uuid.UUID, me: Me, db: DB) -> None:
    me.require("repository.connect")
    connection = owned(db, me, RepositoryConnection, connection_id, "Connection")
    credentials.revoke(db, connection.credential_id)
    credentials.revoke(db, connection.webhook_credential_id)
    connection.status, connection.allow_push = "revoked", False
    audit(db, "repository.revoke", org_id=me.organization_id, actor_id=me.user.id, target=connection)


@router.get("/repositories/connections/{connection_id}/available")
def available_repositories(connection_id: uuid.UUID, me: Me, db: DB):
    me.require("repository.connect")
    connection = owned(db, me, RepositoryConnection, connection_id, "Connection")
    repos = client_for(db, connection).list_repositories()
    connection.last_checked_at = utcnow()
    return [vars(r) for r in repos]


@router.post("/repositories/connections/{connection_id}/webhook", status_code=201)
def create_webhook_secret(connection_id: uuid.UUID, me: Me, db: DB):
    """Generate a signing secret. It is shown once, to be pasted into the GitHub webhook form."""
    me.require("repository.connect")
    connection = owned(db, me, RepositoryConnection, connection_id, "Connection")
    credentials.revoke(db, connection.webhook_credential_id)
    secret = secrets.token_hex(32)
    connection.webhook_credential_id = credentials.store(
        db, me.organization_id, "webhook_secret", "GitHub webhook secret", secret
    ).id
    audit(db, "repository.webhook_secret", org_id=me.organization_id, actor_id=me.user.id, target=connection)
    return {"path": f"/api/v1/webhooks/github/{connection.id}", "secret": secret}


@router.get("/repositories")
def list_repositories(me: Me, db: DB) -> list[s.RepositoryOut]:
    rows = db.scalars(
        select(Repository).where(Repository.organization_id == me.organization_id).order_by(Repository.full_name)
    )
    return [s.RepositoryOut.model_validate(r) for r in rows]


@router.post("/repositories", status_code=201)
def add_repository(body: s.RepositoryIn, me: Me, db: DB) -> s.RepositoryOut:
    me.require("repository.connect")
    connection = owned(db, me, RepositoryConnection, body.connection_id, "Connection")
    info = client_for(db, connection).get_repository(validate_full_name(body.full_name))
    repository = db.scalar(
        select(Repository).where(Repository.connection_id == connection.id, Repository.full_name == info.full_name)
    )
    if not repository:
        repository = Repository(
            organization_id=me.organization_id,
            connection_id=connection.id,
            full_name=info.full_name,
            default_branch=info.default_branch,
            private=info.private,
        )
        db.add(repository)
        db.flush()
        audit(
            db,
            "repository.add",
            org_id=me.organization_id,
            actor_id=me.user.id,
            target=repository,
            name=info.full_name,
        )
    return s.RepositoryOut.model_validate(repository)


def _project_repository(db, me, project_id: uuid.UUID):
    """Repository data is read through a project, so project visibility also protects it."""
    project = require_project(db, me, project_id)
    if not project.repository:
        raise NotFound("No repository is connected to this project", code="repository_required")
    return project, project.repository, client_for(db, project.repository.connection)


@router.get("/projects/{project_id}/repository/branches")
def branches(project_id: uuid.UUID, me: Me, db: DB):
    _, repository, client = _project_repository(db, me, project_id)
    return client.branches(repository.full_name)


@router.get("/projects/{project_id}/repository/commits")
def commits(project_id: uuid.UUID, me: Me, db: DB, branch: str | None = None):
    project, repository, client = _project_repository(db, me, project_id)
    return client.commits(repository.full_name, validate_branch(branch or project.branch))


@router.get("/projects/{project_id}/repository/pulls")
def pulls(project_id: uuid.UUID, me: Me, db: DB):
    _, repository, client = _project_repository(db, me, project_id)
    return client.pull_requests(repository.full_name)


@router.get("/projects/{project_id}/repository/ci")
def ci_status(project_id: uuid.UUID, me: Me, db: DB, ref: str | None = None):
    project, repository, client = _project_repository(db, me, project_id)
    return client.ci_status(repository.full_name, validate_branch(ref or project.branch))


@router.post("/webhooks/github/{connection_id}", status_code=202)
async def github_webhook(connection_id: uuid.UUID, request: Request, db: DB):
    """Authenticated by HMAC signature instead of a session. Replays are ignored by delivery ID."""
    body = await request.body()
    connection = db.get(RepositoryConnection, connection_id)
    if not connection or connection.status != "connected" or not connection.webhook_credential_id:
        raise Unauthenticated("Invalid signature")
    secret = credentials.reveal(db, connection.organization_id, connection.webhook_credential_id) or ""
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.encode(), request.headers.get("x-hub-signature-256", "").encode()):
        raise Unauthenticated("Invalid signature")
    event = request.headers.get("x-github-event", "")[:60]
    delivery = request.headers.get("x-github-delivery", "")[:100]
    try:
        payload = json.loads(body)
        full_name = (payload.get("repository") or {}).get("full_name")
    except (ValueError, AttributeError) as exc:
        raise AppError("The payload is not valid JSON") from exc
    inserted = db.execute(
        insert(WebhookDelivery)
        .values(
            id=uuid.uuid4(),
            organization_id=connection.organization_id,
            connection_id=connection.id,
            delivery_id=delivery,
            event=event,
        )
        .on_conflict_do_nothing()
        .returning(WebhookDelivery.id)
    ).first()
    if not inserted:
        return {"status": "duplicate"}
    repository = db.scalar(
        select(Repository).where(Repository.connection_id == connection.id, Repository.full_name == full_name)
    )
    if repository:
        repository.last_event = {
            "event": event,
            "action": payload.get("action"),
            "ref": payload.get("ref"),
            "at": utcnow().isoformat(),
        }
    return {"status": "accepted"}
