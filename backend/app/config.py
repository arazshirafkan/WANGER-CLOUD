"""Application configuration. Every setting is an environment variable prefixed with ``WANGER_``."""

import base64
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WANGER_", env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    database_url: str = "postgresql+psycopg://wanger:wanger@localhost:5432/wanger"
    data_dir: Path = Path("data")
    log_level: str = "INFO"

    # "version:base64key" pairs, comma separated. The first key encrypts; all of them decrypt.
    encryption_keys: SecretStr = SecretStr("")

    registration_mode: Literal["bootstrap", "open", "closed"] = "bootstrap"
    session_ttl_hours: int = 12
    allowed_origins: list[str] = []
    max_request_bytes: int = 2 * 1024 * 1024
    rate_limit_per_minute: int = 600
    login_rate_limit_per_minute: int = 10
    trusted_proxy_hops: int = 0
    metrics_token: SecretStr = SecretStr("")
    # Workers count executions, failovers and quota failures. This port has no authentication: keep it private.
    worker_metrics_port: int = 0

    # Integrations. Everything that reaches outside this deployment is off by default.
    enable_mock_integrations: bool = True
    enable_real_github: bool = False
    github_api_url: str = "https://api.github.com"
    github_web_url: str = "https://github.com"
    agent_allowed_hosts: list[str] = []
    allow_paid_providers: bool = False

    # Runtimes.
    enable_docker_runtime: bool = True
    enable_local_runtime: bool = False
    allow_workspace_egress: bool = False
    protected_hosts: list[str] = []

    # Execution limits.
    max_workspaces_per_org: int = 10
    max_concurrent_executions_per_org: int = 4
    max_queued_tasks_per_org: int = 50
    default_command_timeout: int = 120
    max_command_timeout: int = 900
    max_output_bytes: int = 256 * 1024
    max_archive_bytes: int = 100 * 1024 * 1024
    max_patch_bytes: int = 1024 * 1024
    idle_after_minutes: int = 15
    idle_stop_after_minutes: int = 60
    log_retention_days: int = 30

    # Worker and retries.
    worker_concurrency: int = 4
    job_lease_seconds: int = 60
    max_attempts_per_agent: int = 3
    max_attempts_per_step: int = 8
    max_fix_cycles: int = 1
    retry_base_seconds: float = 2.0
    retry_max_seconds: float = 120.0
    unknown_quota_cooldown_minutes: int = 60

    dev_key_file: str = Field(default="dev-encryption.key")

    @model_validator(mode="after")
    def _production_guards(self) -> "Settings":
        if self.environment == "production":
            if not self.encryption_keys.get_secret_value():
                raise ValueError("WANGER_ENCRYPTION_KEYS is required in production")
            if self.enable_local_runtime:
                raise ValueError("The local runtime has no isolation and cannot be enabled in production")
            if self.registration_mode == "open":
                raise ValueError("Open registration is not allowed in production")
        return self

    def key_ring(self) -> dict[str, bytes]:
        """Ordered mapping of key version to raw 256-bit key; the first entry is the active key."""
        raw = self.encryption_keys.get_secret_value().strip()
        if not raw:
            raw = self._development_key()
        ring: dict[str, bytes] = {}
        for item in raw.split(","):
            version, _, encoded = item.strip().partition(":")
            key = base64.b64decode(encoded, validate=True) if encoded else b""
            if not version or len(key) != 32:
                raise ValueError("Encryption keys must be 'version:base64(32 bytes)'")
            ring[version] = key
        return ring

    def _development_key(self) -> str:
        """Generate a per-installation key on first use so no shared default key ever exists."""
        import os

        path = self.data_dir / self.dev_key_file
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "w") as handle:
                handle.write("dev1:" + base64.b64encode(os.urandom(32)).decode())
        return path.read_text().strip()


@lru_cache
def get_settings() -> Settings:
    return Settings()
