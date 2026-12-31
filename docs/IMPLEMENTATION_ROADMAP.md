# Implementation roadmap

Updated 2026-12-31.

**VERIFIED**: implemented and covered by automated tests that run the real thing, not a simulation of it. **IMPLEMENTED**: written and tested, but only
against simulated outside services. **PARTIALLY_IMPLEMENTED**, **NOT_IMPLEMENTED**, **BLOCKED** (needs the owner).

| Phase | Item | Status |
| --- | --- | --- |
| 1 Foundation | Repository, configuration, database, migrations, CI | VERIFIED |
| 2 Identity | Accounts, sessions, organizations, roles, invitations, audit log | VERIFIED |
| | Two-factor sign-in, single sign-on | NOT_IMPLEMENTED |
| 3 Repositories | Demo provider with real Git repositories | VERIFIED |
| | GitHub with a fine-grained token: read, publish, webhooks | IMPLEMENTED |
| | GitHub App and OAuth | BLOCKED: app registration |
| 4 Workspaces | Lifecycle, limits, idle stop, templates, Docker and local runtime | VERIFIED |
| | Interactive terminal, dev servers | NOT_IMPLEMENTED |
| 5 Agents | Registry, health, quota state, mock adapter | VERIFIED |
| | OpenAI-compatible adapter | IMPLEMENTED |
| | Command-line agents | BLOCKED: accounts and terms of each provider |
| 6 Orchestration | Workflows, dependencies, retries, approvals, recovery | VERIFIED |
| | Automatic splitting of tasks | NOT_IMPLEMENTED |
| 7 Failover | Detection, handover, waiting, resuming | VERIFIED with mock agents |
| 8 Context | Shared context, history, export | VERIFIED |
| 9 Dashboard | All pages, English and Persian, light and dark, phone to desktop | VERIFIED in Chromium |
| 10 Observability | Logs, metrics, usage | IMPLEMENTED |
| | Dashboards, alerts, tracing | NOT_IMPLEMENTED |
| 11 Cloud | Interface and descriptions | PARTIALLY_IMPLEMENTED |
| | Google Cloud Shell, OCI | BLOCKED: account linking |
| 12 Security | Controls in [Security](SECURITY.md) | VERIFIED by own tests |
| | Independent review | NOT_IMPLEMENTED |
| 13 Deployment | Compose stack, backup, restore | VERIFIED on one machine |
| | Public production deployment | BLOCKED: host, domain, approval |
| 14 Release | Documentation, checklist, cost and security reports | IMPLEMENTED |
| | Other Wanger products | BLOCKED: no API contract |

## Next

1. Connect one real GitHub test repository.
2. Connect one real model and judge the quality of its work.
3. Choose a host and deploy a private staging system.
