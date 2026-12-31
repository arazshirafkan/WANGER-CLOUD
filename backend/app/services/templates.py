"""Versioned environment templates.

Change a template by raising its version. Existing workspaces keep the version they were created with.
"""

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import WorkspaceTemplate

_RESTRICTIONS = ["non-root user", "read-only root filesystem", "no Linux capabilities", "no Docker socket"]


def _template(name: str, image: str, runtime: str, check: list[str], **extra) -> dict:
    return {
        "name": name,
        "version": extra.pop("version", 1),
        "spec": {
            "image": image,
            "runtime_version": runtime,
            "dependencies": [],
            "health_check": check,
            "startup_command": [],
            "suggested_test_command": [],
            "required_environment": [],
            "resources": {"cpu": 1.0, "memory_mb": 1024, "pids": 256},
            "security_restrictions": _RESTRICTIONS,
            "notes": "",
            **extra,
        },
    }


_PY = "python:3.13-slim"
_NODE = "node:22-slim"
_NEEDS_NETWORK = "Installing dependencies needs a workspace with outbound network, which is off by default."

CATALOG = {
    "python": _template(
        "Python",
        _PY,
        "Python 3.13",
        ["python", "--version"],
        suggested_test_command=["python", "-m", "unittest", "discover", "-v"],
    ),
    "nodejs": _template(
        "Node.js", _NODE, "Node.js 22", ["node", "--version"], suggested_test_command=["node", "--test"]
    ),
    "typescript": _template(
        "TypeScript",
        _NODE,
        "Node.js 22",
        ["node", "--version"],
        suggested_test_command=["npm", "test"],
        notes=_NEEDS_NETWORK,
    ),
    "react": _template(
        "React",
        _NODE,
        "Node.js 22",
        ["node", "--version"],
        suggested_test_command=["npm", "test"],
        notes=_NEEDS_NETWORK,
        resources={"cpu": 2.0, "memory_mb": 2048, "pids": 512},
    ),
    "fastapi": _template(
        "FastAPI",
        _PY,
        "Python 3.13",
        ["python", "--version"],
        suggested_test_command=["python", "-m", "pytest"],
        notes=_NEEDS_NETWORK,
    ),
    "fullstack": _template(
        "Full-stack web",
        "nikolaik/python-nodejs:python3.13-nodejs22-slim",
        "Python 3.13 and Node.js 22",
        ["python", "--version"],
        notes=f"Community-maintained image. {_NEEDS_NETWORK}",
        resources={"cpu": 2.0, "memory_mb": 2048, "pids": 512},
    ),
    "postgresql": _template(
        "PostgreSQL client",
        "postgres:17-alpine",
        "PostgreSQL 17",
        ["psql", "--version"],
        notes="Client tools and SQL files. A server does not keep running between commands.",
    ),
    "docker": _template(
        "Dockerfile authoring",
        "docker:28-cli",
        "Docker CLI 28",
        ["docker", "--version"],
        notes="For editing and reviewing Docker files. Images cannot be built: no Docker socket is exposed.",
    ),
    "generic": _template("Any repository", "debian:12-slim", "Debian 12", ["cat", "/etc/debian_version"]),
}


def sync_templates(db: Session) -> None:
    db.execute(select(func.pg_advisory_xact_lock(func.hashtext("templates"))))  # several API processes may start
    for slug, item in CATALOG.items():
        exists = db.scalar(
            select(WorkspaceTemplate).where(
                WorkspaceTemplate.slug == slug, WorkspaceTemplate.version == item["version"]
            )
        )
        if not exists:
            db.execute(update(WorkspaceTemplate).where(WorkspaceTemplate.slug == slug).values(active=False))
            db.add(WorkspaceTemplate(slug=slug, version=item["version"], name=item["name"], spec=item["spec"]))
