# Database

PostgreSQL 16 or newer (CI and Compose use 17). Models: `backend/app/models.py`. Migrations: `backend/migrations`.

| Group | Tables |
| --- | --- |
| Identity | `users`, `auth_sessions`, `organizations`, `memberships`, `invitations` |
| Repositories | `credentials`, `repository_connections`, `repositories`, `webhook_deliveries` |
| Projects | `projects`, `project_members`, `project_contexts` |
| Workspaces | `workspace_templates`, `workspaces`, `workspace_events`, `runtime_health` |
| Agents | `agents` |
| Tasks | `tasks`, `task_dependencies`, `task_events`, `orchestration_runs`, `orchestration_steps`, `approvals`, `execution_artifacts` |
| Execution | `executions`, `execution_logs`, `jobs` |
| Other | `audit_logs`, `notifications` |

## Rules

- Primary keys are UUIDs, except append-only tables, which use increasing numbers.
- Every customer row has `organization_id`. The application filters by it; PostgreSQL row-level security is not used.
- Session and invitation tokens are stored as SHA-256 digests, passwords as Argon2id, credentials as AES-256-GCM ciphertext.
- `audit_logs` has no foreign keys, so entries outlive what they describe. The application only inserts.
- Capabilities and permissions of agents are arrays on `agents`, not separate tables: they are always read together.
- `jobs` is the queue. A partial index covers unfinished jobs.

## Retention

The worker deletes logs, patches, finished jobs and webhook IDs after `WANGER_LOG_RETENTION_DAYS` (30). An approved change can
no longer be published after its patch is deleted. Task history, run results and the audit log are kept.

## Changing the schema

```sh
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head && uv run alembic check
```

Read the generated file before committing. CI applies all migrations, checks them against the models, reverses them and applies
them again. Take a backup before upgrading; prefer restoring it to running a downgrade on real data.
