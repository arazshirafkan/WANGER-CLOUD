# Testing

All tests use mock agents and local Git repositories. They need no accounts and cost nothing.

| Suite | Command | Needs |
| --- | --- | --- |
| Backend | `cd backend && uv run pytest -n 4 --ignore tests/test_docker_runtime.py` | PostgreSQL |
| Containers | `cd backend && uv run pytest tests/test_docker_runtime.py` | PostgreSQL, Docker |
| Static checks | `uv run ruff check . && uv run ruff format --check . && uv run mypy app` | – |
| Web components | `cd frontend && npm test` | – |
| Types and build | `cd frontend && npm run build` | – |
| Browser | `cd frontend && npm run e2e` | PostgreSQL, Chromium (`npx playwright install chromium`) |

Backend tests use `TEST_DATABASE_ADMIN_URL`, browser tests `E2E_DATABASE_ADMIN_URL` (both default to `wanger:wanger@localhost:5432/postgres`). They create
their own databases; `wanger_e2e` is dropped at every start.

The browser test can also run against a deployment **with an empty database**:

```sh
E2E_BASE_URL=http://localhost:8080 E2E_RUNTIME=docker npm run e2e
```

`E2E_SCREENSHOTS=/some/directory` saves a picture of every screen.

## What is covered

- **Backend:** roles and organization separation, sessions, encryption, workspace lifecycle and limits, every failure category, handover, waiting, crash
  recovery, lost leases, approvals, publishing, Git attacks, secrets in stored data.
- **Containers:** user, capabilities, network, memory and process limits, time-outs, separation, symlink attacks, one full workflow.
- **Components:** navigation, forms, permissions, loading, empty and error states, Persian, accessibility rules, hostile text.
- **Browser:** the full story from first account to pull request, with a quota failure. On every screen: accessibility rules including contrast, no sideways
  scrolling at 390 px, no script or server errors.

## Not covered

Real GitHub and AI services, load, other browsers than Chromium, screen readers, TLS.
