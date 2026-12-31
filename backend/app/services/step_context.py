"""Builds the bounded, project-scoped request an agent receives."""

import io
import tarfile
from pathlib import PurePosixPath

from sqlalchemy.orm import Session

from app.agents.base import AgentRequest
from app.models import OrchestrationRun, OrchestrationStep, ProjectContext, Task
from app.security.redaction import contains_secret, redact, redact_value

MAX_FILE = 64 * 1024
SENSITIVE_NAMES = (".env", "id_rsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc", "credentials.json")
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore")
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "dist", "build"}
# Changing these alters what runs with elevated rights after a push, so reviewers are told explicitly.
PRIVILEGED_PATHS = (".github/", ".gitlab-ci", "Jenkinsfile", ".circleci/")


def is_sensitive(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    if name in (".env.example", ".env.sample"):
        return False
    return name in SENSITIVE_NAMES or name.startswith(".env.") or name.endswith(SENSITIVE_SUFFIXES)


def readable_files(archive: bytes) -> tuple[dict[str, str], list[str]]:
    """Return (text files an agent may see, names withheld because they look like secrets)."""
    files: dict[str, str] = {}
    withheld: list[str] = []
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar:
            path = PurePosixPath(member.name)
            if not member.isreg() or member.size > MAX_FILE or SKIP_DIRS & set(path.parts):
                continue
            name = str(path)
            handle = tar.extractfile(member)
            assert handle
            try:
                text = handle.read().decode()
            except UnicodeDecodeError:
                continue
            if is_sensitive(name) or contains_secret(text):
                withheld.append(name)
            elif "\x00" not in text:
                files[name] = text
    return files, withheld


def build_request(
    db: Session, run: OrchestrationRun, step: OrchestrationStep, task: Task, archive: bytes, limit: int
) -> tuple[AgentRequest, list[str]]:
    files, withheld = readable_files(archive)
    done = [s for s in run.steps if s.result and s.key != step.key]
    changed = [p for s in done for p in (s.result or {}).get("files", [])]
    context = db.query(ProjectContext).filter_by(project_id=task.project_id).one_or_none()
    names = sorted(files)
    info = redact_value(
        {
            "objective": context.objective if context else "",
            "decisions": (context.decisions if context else [])[-10:],
            "completed_steps": [
                {
                    "step": s.key,
                    "summary": (s.result or {}).get("summary", ""),
                    "plan": (s.result or {}).get("plan", []),
                }
                for s in done
            ],
            "changed_files": changed,
            "all_files": names[:300],
            "withheld_files": withheld,
            **({"test_result": step.data["test"]} if "test" in step.data else {}),
        }
    )
    wanted = [*changed, *task.file_references, *(context.file_references if context else []), *names]
    selected: dict[str, str] = {}
    budget = int(limit * 0.8) - len(str(info)) - len(task.description)
    for name in dict.fromkeys(wanted):
        if name in files and len(files[name]) <= budget:
            selected[name] = files[name]
            budget -= len(files[name])
    request = AgentRequest(
        role=step.category,
        task_title=redact(task.title),
        task_description=redact(task.description),
        context=info,
        files=selected,
        feedback=redact(run.feedback),
    )
    return request, withheld
