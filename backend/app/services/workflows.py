"""Workflow definitions: which steps a task goes through and what each step needs from an agent."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    key: str
    kind: str  # agent | test | approval
    category: str = ""
    depends_on: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    preferred: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ("workspace.read",)
    # On a failed test or a requested change, work restarts from the step with this flag.
    produces_changes: bool = False


@dataclass(frozen=True)
class Workflow:
    id: str
    steps: tuple[Step, ...]


_WRITE = ("workspace.read", "workspace.write")
_EXEC = ("workspace.read", "workspace.exec")


def _testing(after: str) -> Step:
    return Step("testing", "test", "testing", (after,), ("test_analysis",), permissions=_EXEC)


WORKFLOWS = {
    w.id: w
    for w in (
        Workflow(
            "standard",
            (
                Step("architecture", "agent", "architecture", (), ("planning",)),
                Step(
                    "development",
                    "agent",
                    "developer",
                    ("architecture",),
                    ("code_generation",),
                    ("debugging",),
                    _WRITE,
                    True,
                ),
                _testing("development"),
                Step("review", "agent", "review", ("testing",), ("code_review",)),
                Step("security", "agent", "security", ("testing",), ("security_review",)),
                Step("approval", "approval", depends_on=("review", "security")),
            ),
        ),
        Workflow(
            "quick",
            (
                Step(
                    "development",
                    "agent",
                    "developer",
                    (),
                    ("code_generation",),
                    ("debugging",),
                    _WRITE,
                    True,
                ),
                _testing("development"),
                Step("approval", "approval", depends_on=("testing",)),
            ),
        ),
        Workflow(
            "documentation",
            (
                Step(
                    "documentation",
                    "agent",
                    "documentation",
                    (),
                    ("documentation",),
                    permissions=_WRITE,
                    produces_changes=True,
                ),
                Step("review", "agent", "review", ("documentation",), ("code_review",)),
                Step("approval", "approval", depends_on=("review",)),
            ),
        ),
    )
}


def definition(workflow: str, key: str) -> Step:
    return next(s for s in WORKFLOWS[workflow].steps if s.key == key)
