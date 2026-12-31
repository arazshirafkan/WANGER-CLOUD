"""Adapter for any service that speaks the OpenAI chat-completions protocol.

That includes self-hosted servers such as Ollama, vLLM and llama.cpp as well as many hosted providers.
The host must be on the operator's allowlist, which stops users pointing the server at internal systems.
"""

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx

from app.agents.base import (
    CAPABILITIES,
    AdapterDeclaration,
    AgentConfig,
    AgentError,
    AgentRequest,
    AgentResult,
    AgentUsage,
    build_messages,
    parse_output,
)
from app.config import get_settings
from app.errors import AppError
from app.states import ErrorCategory

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
QUOTA_CODES = {"insufficient_quota", "quota_exceeded", "billing_hard_limit_reached", "usage_limit_reached"}


class OpenAICompatibleAdapter:
    def __init__(self, transport: httpx.BaseTransport | None = None):
        self._transport = transport

    def declaration(self) -> AdapterDeclaration:
        return AdapterDeclaration(
            id="openai-compatible",
            name="OpenAI-compatible API",
            capabilities=tuple(CAPABILITIES),
            authentication="Bearer API key, stored encrypted. Optional for self-hosted servers.",
            usage_limits="Set by the provider and not exposed by this protocol. Shown as unknown.",
            context_limits="Set per agent. Must match the chosen model.",
            execution_limits="One request per step. No tools and no streaming.",
            timeout_behavior="The request is abandoned at the agent timeout. The provider may still bill it.",
            retry_behavior="The orchestrator retries. Retry-After is honoured.",
            tools="None. The agent proposes changes and the platform applies them.",
            cancellation="Takes effect when the request returns or times out",
            error_categories=(
                "QUOTA_EXHAUSTED",
                "RATE_LIMITED",
                "AUTHENTICATION",
                "CONTEXT_LIMIT",
                "TIMEOUT",
                "AGENT_UNAVAILABLE",
                "INFRASTRUCTURE",
                "INVALID_OUTPUT",
            ),
            data_boundary="external",
            billing="unknown",
            config_fields=("base_url", "json_mode", "input_cost_per_million", "output_cost_per_million"),
        )

    def validate(self, config: AgentConfig) -> None:
        url = urlsplit(str(config.options.get("base_url", "")))
        allowed = get_settings().agent_allowed_hosts
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.query or url.fragment:
            raise AppError("base_url must be a plain http(s) URL", code="invalid_agent_config")
        if url.netloc not in allowed:
            raise AppError(
                f"{url.netloc} is not in WANGER_AGENT_ALLOWED_HOSTS. Ask the operator to add it.",
                code="agent_host_not_allowed",
            )
        if config.credential and url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1"):
            raise AppError("An API key can only be sent over https", code="invalid_agent_config")
        for name in ("input_cost_per_million", "output_cost_per_million"):
            value = config.options.get(name)
            if value is not None and (not isinstance(value, int | float) or value < 0):
                raise AppError(f"{name} must be a positive number", code="invalid_agent_config")

    def _client(self, config: AgentConfig, timeout: float) -> httpx.Client:
        headers = {"Authorization": f"Bearer {config.credential}"} if config.credential else {}
        return httpx.Client(
            base_url=str(config.options["base_url"]).rstrip("/") + "/",
            headers=headers,
            timeout=timeout,
            transport=self._transport,
            follow_redirects=False,
        )

    def check(self, config: AgentConfig) -> tuple[bool, str]:
        """List models: verifies address and credential without generating billable tokens."""
        try:
            self.validate(config)
            with self._client(config, 10) as http:
                response = http.get("models")
        except AppError as exc:
            return False, exc.message
        except httpx.HTTPError as exc:
            return False, f"Not reachable ({type(exc).__name__})"
        if response.status_code in (401, 403):
            return False, "The credential was rejected"
        if not response.is_success:
            return False, f"Provider returned status {response.status_code}"
        return True, "Reachable, and the credential was accepted"

    def run(self, config: AgentConfig, request: AgentRequest, should_cancel: Callable[[], bool]) -> AgentResult:
        self.validate(config)
        body: dict = {"model": config.model, "messages": build_messages(request)}
        if config.options.get("json_mode", True):
            body["response_format"] = {"type": "json_object"}
        deadline = time.monotonic() + config.timeout_seconds
        try:
            with (
                self._client(config, config.timeout_seconds) as http,
                http.stream("POST", "chat/completions", json=body) as response,
            ):
                content = bytearray()
                for chunk in response.iter_bytes():
                    content += chunk
                    if len(content) > MAX_RESPONSE_BYTES:
                        raise AgentError(ErrorCategory.INVALID_OUTPUT, "The response is too large")
                    if time.monotonic() > deadline:
                        raise AgentError(ErrorCategory.TIMEOUT, "The provider did not finish in time")
                    if should_cancel():
                        raise AgentError(ErrorCategory.CANCELLED, "Cancelled")
        except httpx.TimeoutException as exc:
            raise AgentError(ErrorCategory.TIMEOUT, "The provider did not answer in time") from exc
        except httpx.HTTPError as exc:
            raise AgentError(ErrorCategory.INFRASTRUCTURE, "The provider could not be reached") from exc
        reply = httpx.Response(response.status_code, headers=_plain(response.headers), content=bytes(content))
        if not reply.is_success:
            raise _error(reply)
        try:
            data = reply.json()
            text = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise AgentError(ErrorCategory.INVALID_OUTPUT, "The provider response has no message") from exc
        return AgentResult(
            parse_output(text or ""), AgentUsage(usage.get("prompt_tokens"), usage.get("completion_tokens"))
        )


def _plain(headers: httpx.Headers) -> dict[str, str]:
    """The body was already decompressed while streaming."""
    return {k: v for k, v in headers.items() if k not in ("content-encoding", "content-length", "transfer-encoding")}


def _error(response: httpx.Response) -> AgentError:
    try:
        error = response.json().get("error") or {}
        code = str(error.get("code") or error.get("type") or "") if isinstance(error, dict) else ""
    except (ValueError, AttributeError):
        code = ""
    status = response.status_code
    if status == 402 or code in QUOTA_CODES:
        return AgentError(ErrorCategory.QUOTA_EXHAUSTED, "The provider quota is used up", retry_at=_retry(response))
    if status == 429:
        return AgentError(ErrorCategory.RATE_LIMITED, "The provider is limiting requests", retry_at=_retry(response))
    if status in (401, 403):
        return AgentError(ErrorCategory.AUTHENTICATION, "The provider rejected the credential")
    if status == 413 or code == "context_length_exceeded":
        return AgentError(ErrorCategory.CONTEXT_LIMIT, "The request is too large for this model")
    if status >= 500:
        return AgentError(ErrorCategory.AGENT_UNAVAILABLE, f"The provider failed with status {status}")
    return AgentError(ErrorCategory.TASK_FAILED, f"The provider refused the request with status {status}")


def _retry(response: httpx.Response) -> datetime | None:
    value = response.headers.get("retry-after", "")
    try:
        return datetime.now(UTC) + timedelta(seconds=min(float(value), 30 * 86400))
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(value)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None
