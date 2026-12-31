import uuid

from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import AppError
from app.github.base import GitHubClient
from app.github.mock import MockGitHub
from app.github.rest import GitHubRest
from app.models import RepositoryConnection
from app.services import credentials


def make_client(provider: str, org_id: uuid.UUID, token: str | None) -> GitHubClient:
    settings = get_settings()
    if provider == "mock":
        if not settings.enable_mock_integrations:
            raise AppError("Mock integrations are disabled", code="provider_disabled")
        return MockGitHub(org_id)
    if provider == "github":
        if not settings.enable_real_github:
            raise AppError(
                "GitHub access is off in this deployment. Set WANGER_ENABLE_REAL_GITHUB=true to use it.",
                code="provider_disabled",
            )
        return GitHubRest(token)
    raise AppError("Unknown repository provider", code="unknown_provider")


def client_for(db: Session, connection: RepositoryConnection) -> GitHubClient:
    if connection.status != "connected":
        raise AppError("This repository connection was revoked", code="connection_revoked")
    token = credentials.reveal(db, connection.organization_id, connection.credential_id)
    return make_client(connection.provider, connection.organization_id, token)
