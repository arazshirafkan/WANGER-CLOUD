import os
import tempfile
from pathlib import Path

ADMIN_URL = os.environ.get("TEST_DATABASE_ADMIN_URL", "postgresql://wanger:wanger@localhost:5432/postgres")
WORKER = os.environ.get("PYTEST_XDIST_WORKER", "main")
DB_NAME = f"wanger_test_{WORKER}"
DATA = Path(tempfile.mkdtemp(prefix="wanger-test-"))

os.environ.update(
    WANGER_ENVIRONMENT="test",
    WANGER_DATABASE_URL=ADMIN_URL.replace("postgresql://", "postgresql+psycopg://").rsplit("/", 1)[0] + f"/{DB_NAME}",
    WANGER_DATA_DIR=str(DATA),
    WANGER_ENABLE_LOCAL_RUNTIME="true",
    WANGER_REGISTRATION_MODE="open",
    WANGER_LOG_LEVEL="ERROR",
    WANGER_LOGIN_RATE_LIMIT_PER_MINUTE="10000",
    WANGER_RATE_LIMIT_PER_MINUTE="100000",
    WANGER_METRICS_TOKEN="test-metrics-token",
)

import psycopg  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.api.ratelimit import limiter  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import get_engine, session_scope  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import Base  # noqa: E402
from app.services.templates import sync_templates  # noqa: E402
from tests.helpers import Org  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def database():
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)')
        admin.execute(f'CREATE DATABASE "{DB_NAME}"')
    # Tests run on the migrated schema, so a missing migration fails here.
    command.upgrade(Config(str(Path(__file__).parent.parent / "alembic.ini")), "head")
    yield
    get_engine().dispose()
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)')


@pytest.fixture(autouse=True)
def clean(database):
    yield
    limiter.reset()
    names = ", ".join(t.name for t in Base.metadata.sorted_tables)
    with get_engine().begin() as connection:
        connection.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


@pytest.fixture
def settings(monkeypatch):
    """Change settings for one test: ``settings(max_workspaces_per_org=1)``."""

    def change(**values):
        for key, value in values.items():
            monkeypatch.setattr(get_settings(), key, value)

    change(retry_base_seconds=0.01)
    return change


@pytest.fixture(scope="session")
def app(database):
    return create_app()


@pytest.fixture
def client(app):
    with session_scope() as db:
        sync_templates(db)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def org(client) -> Org:
    return Org.register(client, "owner@example.com")


@pytest.fixture
def other(client) -> Org:
    return Org.register(client, "stranger@example.com")
