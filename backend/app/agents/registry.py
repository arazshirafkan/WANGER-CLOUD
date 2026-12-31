from app.agents.base import AgentAdapter, AgentConfig
from app.agents.mock import MockAdapter
from app.agents.openai_compatible import OpenAICompatibleAdapter
from app.config import get_settings
from app.errors import AppError
from app.models import Agent

_adapters: dict[str, AgentAdapter] = {"mock": MockAdapter(), "openai-compatible": OpenAICompatibleAdapter()}


def adapters() -> dict[str, AgentAdapter]:
    """New providers are added by registering an adapter here; the orchestrator does not change."""
    if get_settings().enable_mock_integrations:
        return dict(_adapters)
    return {k: v for k, v in _adapters.items() if k != "mock"}


def get_adapter(provider: str) -> AgentAdapter:
    adapter = adapters().get(provider)
    if not adapter:
        raise AppError("Unknown or disabled agent provider", code="unknown_provider")
    return adapter


def register_adapter(provider: str, adapter: AgentAdapter) -> None:
    _adapters[provider] = adapter


def config_for(agent: Agent, credential: str | None, call_index: int = 0) -> AgentConfig:
    return AgentConfig(
        model=agent.model,
        timeout_seconds=agent.timeout_seconds,
        context_limit_chars=agent.context_limit_chars,
        options=agent.config,
        credential=credential,
        call_index=call_index,
    )
