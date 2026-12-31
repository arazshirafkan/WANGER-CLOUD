# Wanger Cloud

A self-hosted control plane where several AI coding agents work on one repository, hand work over to each
other when one runs out of quota, and never publish anything without a person.

**Status: early, not production-ready.** The complete workflow runs and is tested with mock agents and a mock
GitHub. No real AI provider, GitHub account or cloud has been connected yet. See the
[roadmap](docs/IMPLEMENTATION_ROADMAP.md) and [known limitations](docs/KNOWN_LIMITATIONS.md).

## What it does

1. You connect a repository, create a project and an isolated workspace, and register agents.
2. You describe a change. Agents plan it, write it, analyse the tests, and review it.
3. If an agent runs out of quota, finished work is kept and a compatible agent continues. If there is none, the
   task waits and continues by itself later.
4. The exit code of your test command decides whether tests passed, not an agent.
5. You see the exact diff and approve it. A separate, confirmed action pushes that diff to a new branch and
   opens a pull request. Nothing is merged automatically.

The interface is in English and Persian (right to left).

## Try it

Requires Docker with Compose. No accounts and no paid services.

```sh
./scripts/create-env.sh
docker compose up -d --build --wait
```

Open <http://localhost:8080> and create the first account. The overview lists the next steps: connect the demo
repository, create a project with test command `python -m unittest discover`, add the mock team, create a
workspace and start a task. One mock developer is set up to run out of quota, so you see a handover.

> The worker controls Docker, which equals root on that machine. Do not run it next to anything important.

## Develop

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/), Node 24, Git and PostgreSQL 16+.

```sh
cd backend
uv sync
export WANGER_DATABASE_URL=postgresql+psycopg://wanger:wanger@localhost:5432/wanger
uv run alembic upgrade head
uv run uvicorn --factory app.main:create_app --reload   # API on :8000
uv run python -m app.worker                             # in a second terminal
cd ../frontend && npm ci && npm run dev                 # UI on :5173
```

Tests: see [docs/TESTING.md](docs/TESTING.md).

## Documentation

| | |
| --- | --- |
| Product | [Requirements](docs/PRODUCT_REQUIREMENTS.md) · [Roadmap and status](docs/IMPLEMENTATION_ROADMAP.md) · [Known limitations](docs/KNOWN_LIMITATIONS.md) · [Initial audit](docs/PROJECT_AUDIT.md) |
| Design | [Architecture](docs/ARCHITECTURE.md) · [Database](docs/DATABASE.md) · [API](docs/API.md) · [Orchestration](docs/ORCHESTRATION.md) · [Agent adapters](docs/AGENT_ADAPTERS.md) · [Workspaces](docs/WORKSPACES.md) · [Cloud providers](docs/CLOUD_PROVIDERS.md) |
| Security | [Security](docs/SECURITY.md) · [Threat model](docs/THREAT_MODEL.md) |
| Running it | [Deployment](docs/DEPLOYMENT.md) · [Operations](docs/OPERATIONS.md) · [Cost model](docs/COST_MODEL.md) · [Testing](docs/TESTING.md) |
