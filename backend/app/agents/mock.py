"""Deterministic agent for tests and demos. Free, offline and clearly labelled as a mock.

``options["script"]`` is a list of outcomes consumed one per call, for example
``["quota_exhausted", "ok"]``. When it runs out, every further call succeeds.
"""

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.agents.base import (
    CAPABILITIES,
    AdapterDeclaration,
    AgentConfig,
    AgentError,
    AgentOutput,
    AgentRequest,
    AgentResult,
    AgentUsage,
    FileChange,
    Finding,
    parse_output,
)
from app.errors import AppError
from app.states import ErrorCategory

FAILURES: dict[str, tuple[ErrorCategory, str]] = {
    "quota_exhausted": (ErrorCategory.QUOTA_EXHAUSTED, "Simulated: the provider quota is used up"),
    "rate_limited": (ErrorCategory.RATE_LIMITED, "Simulated: too many requests"),
    "authentication": (ErrorCategory.AUTHENTICATION, "Simulated: the credential was rejected"),
    "unavailable": (ErrorCategory.AGENT_UNAVAILABLE, "Simulated: the provider is down"),
    "network": (ErrorCategory.INFRASTRUCTURE, "Simulated: network failure"),
    "context_limit": (ErrorCategory.CONTEXT_LIMIT, "Simulated: the request is too large"),
    "timeout": (ErrorCategory.TIMEOUT, "Simulated: no answer in time"),
}
OUTCOMES = {"ok", "invalid_output", "broken_code", "request_changes", "reject", "forbidden_path", *FAILURES}

FEATURE = """def greet(name: str) -> str:
    return f"Hello, {name}!"


def farewell(name: str) -> str:
    return f"Goodbye, {name}!"
"""
FEATURE_TEST = """import unittest

from greeting import farewell


class FarewellTest(unittest.TestCase):
    def test_says_goodbye_by_name(self):
        self.assertEqual(farewell("Wanger"), "Goodbye, Wanger!")


if __name__ == "__main__":
    unittest.main()
"""


class MockAdapter:
    def declaration(self) -> AdapterDeclaration:
        return AdapterDeclaration(
            id="mock",
            name="Mock agent",
            capabilities=tuple(CAPABILITIES),
            authentication="None",
            usage_limits="None. Quota failures are simulated from a script.",
            context_limits="Set per agent",
            execution_limits="Returns fixed responses. It does not understand the task.",
            timeout_behavior="Simulated",
            retry_behavior="Follows the orchestrator policy",
            tools="None",
            cancellation="Supported",
            error_categories=tuple(str(c) for c, _ in FAILURES.values()),
            data_boundary="internal",
            billing="free",
            config_fields=("script", "delay_seconds"),
        )

    def validate(self, config: AgentConfig) -> None:
        script = config.options.get("script", [])
        delay = config.options.get("delay_seconds", 0)
        if not isinstance(script, list) or any(s not in OUTCOMES for s in script):
            raise AppError(f"script entries must be one of {sorted(OUTCOMES)}", code="invalid_agent_config")
        if not isinstance(delay, int | float) or not 0 <= delay <= 600:
            raise AppError("delay_seconds must be between 0 and 600", code="invalid_agent_config")

    def check(self, config: AgentConfig) -> tuple[bool, str]:
        return True, "Mock agent is always available"

    def run(self, config: AgentConfig, request: AgentRequest, should_cancel: Callable[[], bool]) -> AgentResult:
        deadline = time.monotonic() + config.options.get("delay_seconds", 0)
        started = time.monotonic()
        while time.monotonic() < deadline:
            if should_cancel():
                raise AgentError(ErrorCategory.CANCELLED, "Cancelled")
            if time.monotonic() - started > config.timeout_seconds:
                raise AgentError(ErrorCategory.TIMEOUT, "The agent did not answer in time")
            time.sleep(0.05)
        script = config.options.get("script", [])
        outcome = script[config.call_index] if config.call_index < len(script) else "ok"
        if outcome in FAILURES:
            category, message = FAILURES[outcome]
            retry_at = datetime.now(UTC) + timedelta(hours=1) if outcome == "quota_exhausted" else None
            raise AgentError(category, message, retry_at=retry_at)
        if outcome == "invalid_output":
            parse_output("this is not json")
        size = sum(len(v) for v in request.files.values()) + len(request.task_description)
        return AgentResult(self._respond(request, outcome), AgentUsage(size // 4, 120))

    @staticmethod
    def _respond(request: AgentRequest, outcome: str) -> AgentOutput:
        role = request.role
        if role == "architecture":
            return AgentOutput(
                summary=f"Plan for: {request.task_title}",
                plan=[
                    "Add the function next to the existing one",
                    "Cover it with a unit test",
                    "Run all tests",
                ],
            )
        if role in ("developer", "debugging"):
            if outcome == "forbidden_path":
                return AgentOutput(
                    summary="Tries to leave the repository",
                    files=[FileChange(path="../../etc/passwd", content="x")],
                )
            code = FEATURE.replace("Goodbye", "Bye") if outcome == "broken_code" else FEATURE
            return AgentOutput(
                summary="Added farewell() with a unit test",
                files=[
                    FileChange(path="greeting.py", content=code),
                    FileChange(path="test_farewell.py", content=FEATURE_TEST),
                ],
            )
        if role == "documentation":
            readme = request.files.get("README.md", "")
            return AgentOutput(
                summary="Documented the task in the README",
                files=[FileChange(path="README.md", content=f"{readme}\n## Notes\n\n{request.task_title}\n")],
            )
        if role == "testing":
            code = request.context.get("test_result", {}).get("exit_code")
            return AgentOutput(summary=f"The test command finished with exit code {code}")
        if outcome in ("request_changes", "reject"):
            return AgentOutput(
                summary="Problems found",
                verdict=outcome,
                findings=[Finding(severity="high", message="Simulated finding")],
            )
        return AgentOutput(summary=f"No problems found by the {role} agent", verdict="approve")
