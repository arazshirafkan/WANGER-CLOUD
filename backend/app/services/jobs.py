"""Durable job queue on PostgreSQL.

A broker such as Redis is not needed at this scale: one database keeps job and domain state in the same
transaction, so work can be neither lost nor started for a change that was rolled back.
"""

import uuid
from datetime import timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Job, utcnow
from app.observability import log_context

MAX_JOB_ATTEMPTS = 5


class Defer(Exception):
    """Put the job back without counting an attempt, e.g. while a workspace is busy."""

    def __init__(self, seconds: float):
        super().__init__(f"deferred {seconds}s")
        self.seconds = seconds


class LeaseLost(Exception):
    """Another worker took over; discard whatever this one was doing."""


def enqueue(db: Session, kind: str, payload: dict, *, priority: int = 2, delay: float = 0) -> Job:
    job = Job(
        kind=kind,
        payload={k: str(v) for k, v in payload.items()},
        priority=priority,
        run_at=utcnow() + timedelta(seconds=delay),
        correlation_id=log_context.get().get("correlation_id", ""),
    )
    db.add(job)
    db.flush()
    return job


def claim(db: Session, *, ignore_schedule: bool = False) -> Job | None:
    """Take the next due job, or one whose worker stopped renewing its lease."""
    now = utcnow()
    due = Job.status == "QUEUED"
    if not ignore_schedule:
        due &= Job.run_at <= now
    job = db.scalars(
        select(Job)
        .where(or_(due, (Job.status == "RUNNING") & (Job.lease_until < now)))
        .order_by(Job.priority, Job.run_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).first()
    if job:
        job.status = "RUNNING"
        job.attempts += 1
        job.lease_token = uuid.uuid4()
        job.lease_until = now + timedelta(seconds=get_settings().job_lease_seconds)
    return job


def renew(db: Session, tokens: list[uuid.UUID]) -> None:
    if tokens:
        db.execute(
            update(Job)
            .where(Job.lease_token.in_(tokens), Job.status == "RUNNING")
            .values(lease_until=utcnow() + timedelta(seconds=get_settings().job_lease_seconds))
        )


def check_lease(db: Session, job: Job) -> None:
    """Fencing: call in the transaction that records a result."""
    token = db.scalar(select(Job.lease_token).where(Job.id == job.id, Job.status == "RUNNING").with_for_update())
    if token != job.lease_token:
        raise LeaseLost(str(job.id))
