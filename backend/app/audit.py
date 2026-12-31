"""Audit trail, task history and notifications."""

import uuid

from sqlalchemy.orm import Session

from app.models import AuditLog, Notification, Task, TaskEvent
from app.observability import log_context
from app.security.redaction import redact, redact_value


def audit(
    db: Session,
    action: str,
    *,
    org_id: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
    target: object | None = None,
    **data,
) -> None:
    db.add(
        AuditLog(
            organization_id=org_id,
            actor_id=actor_id,
            actor_type="user" if actor_id else "system",
            action=action,
            target_type=getattr(target, "__tablename__", ""),
            target_id=str(getattr(target, "id", "")),
            data=redact_value(data),
            request_id=log_context.get().get("request_id", ""),
        )
    )


def task_event(
    db: Session,
    task: Task,
    kind: str,
    message: str = "",
    *,
    run_id: uuid.UUID | None = None,
    step_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    **data,
) -> None:
    db.add(
        TaskEvent(
            organization_id=task.organization_id,
            task_id=task.id,
            run_id=run_id,
            step_id=step_id,
            kind=kind,
            message=redact(message),
            data=redact_value(data),
            actor_id=actor_id,
        )
    )


def notify(db: Session, org_id: uuid.UUID, user_id: uuid.UUID | None, kind: str, title: str, link: str = ""):
    if user_id:
        db.add(Notification(organization_id=org_id, user_id=user_id, kind=kind, title=redact(title)[:300], link=link))
