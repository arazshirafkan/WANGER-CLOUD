"""State machines. A transition that is not listed here is rejected."""

from enum import StrEnum

from app.errors import Conflict


class WorkspaceStatus(StrEnum):
    CREATING = "CREATING"
    READY = "READY"
    RUNNING = "RUNNING"
    IDLE = "IDLE"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"
    DELETING = "DELETING"
    DELETED = "DELETED"


class TaskStatus(StrEnum):
    DRAFT = "DRAFT"
    READY = "READY"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    WAITING_FOR_AGENT = "WAITING_FOR_AGENT"
    WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    BLOCKED = "BLOCKED"


class StepStatus(StrEnum):
    PENDING = "PENDING"
    READY = "READY"
    RUNNING = "RUNNING"
    WAITING_FOR_AGENT = "WAITING_FOR_AGENT"
    WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class ExecutionStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"
    CANCELLED = "CANCELLED"
    UNKNOWN = "UNKNOWN"  # the worker died mid-flight; the real outcome was never observed


class ErrorCategory(StrEnum):
    """Why something did not succeed. The orchestrator chooses its reaction from this."""

    TASK_FAILED = "TASK_FAILED"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    RATE_LIMITED = "RATE_LIMITED"
    AGENT_UNAVAILABLE = "AGENT_UNAVAILABLE"
    AUTHENTICATION = "AUTHENTICATION"
    CONTEXT_LIMIT = "CONTEXT_LIMIT"
    TIMEOUT = "TIMEOUT"
    INFRASTRUCTURE = "INFRASTRUCTURE"
    INVALID_OUTPUT = "INVALID_OUTPUT"
    TEST_FAILED = "TEST_FAILED"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"
    SECURITY_REJECTED = "SECURITY_REJECTED"
    CANCELLED = "CANCELLED"


W, T, S = WorkspaceStatus, TaskStatus, StepStatus

TRANSITIONS: dict[type[StrEnum], dict[StrEnum, set[StrEnum]]] = {
    WorkspaceStatus: {
        W.CREATING: {W.READY, W.FAILED, W.DELETING},
        W.READY: {W.RUNNING, W.IDLE, W.STOPPING, W.FAILED, W.DELETING},
        W.RUNNING: {W.READY, W.FAILED},
        W.IDLE: {W.READY, W.RUNNING, W.STOPPING, W.FAILED, W.DELETING},
        W.STOPPING: {W.STOPPED, W.FAILED},
        W.STOPPED: {W.READY, W.FAILED, W.DELETING},
        W.FAILED: {W.CREATING, W.READY, W.DELETING},
        W.DELETING: {W.DELETED, W.FAILED},
        W.DELETED: set(),
    },
    TaskStatus: {
        T.DRAFT: {T.READY, T.CANCELLED},
        T.READY: {T.DRAFT, T.QUEUED, T.BLOCKED, T.CANCELLED},
        T.QUEUED: {T.RUNNING, T.BLOCKED, T.FAILED, T.CANCELLED},
        T.RUNNING: {
            T.WAITING_FOR_AGENT,
            T.WAITING_FOR_APPROVAL,
            T.SUCCEEDED,
            T.FAILED,
            T.BLOCKED,
            T.CANCELLED,
        },
        T.WAITING_FOR_AGENT: {T.RUNNING, T.WAITING_FOR_APPROVAL, T.FAILED, T.BLOCKED, T.CANCELLED},
        T.WAITING_FOR_APPROVAL: {
            T.RUNNING,
            T.WAITING_FOR_AGENT,
            T.SUCCEEDED,
            T.FAILED,
            T.BLOCKED,
            T.CANCELLED,
        },
        T.SUCCEEDED: set(),
        T.FAILED: {T.QUEUED, T.CANCELLED},
        T.CANCELLED: {T.QUEUED},
        T.BLOCKED: {T.QUEUED, T.READY, T.CANCELLED},
    },
    StepStatus: {
        S.PENDING: {S.READY, S.CANCELLED},
        S.READY: {S.RUNNING, S.WAITING_FOR_AGENT, S.WAITING_FOR_APPROVAL, S.FAILED, S.CANCELLED},
        S.RUNNING: {
            S.READY,
            S.WAITING_FOR_AGENT,
            S.WAITING_FOR_APPROVAL,
            S.SUCCEEDED,
            S.FAILED,
            S.CANCELLED,
        },
        S.WAITING_FOR_AGENT: {S.READY, S.CANCELLED},
        S.WAITING_FOR_APPROVAL: {S.READY, S.SUCCEEDED, S.WAITING_FOR_AGENT, S.FAILED, S.CANCELLED},
        S.SUCCEEDED: {S.PENDING},  # reopened by a fix cycle
        S.FAILED: {S.PENDING},
        S.CANCELLED: {S.PENDING},
    },
}

ACTIVE_TASK = {T.QUEUED, T.RUNNING, T.WAITING_FOR_AGENT, T.WAITING_FOR_APPROVAL}


def transition(entity, new: StrEnum) -> str:
    """Move ``entity.status`` to ``new`` or raise. Returns the previous status."""
    kind = type(new)
    old = kind(entity.status)
    if new not in TRANSITIONS[kind][old]:
        raise Conflict(f"Cannot move from {old} to {new}", code="invalid_transition")
    entity.status = str(new)
    return str(old)
