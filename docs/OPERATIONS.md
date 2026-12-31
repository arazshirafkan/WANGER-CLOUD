# Operations

## Health

| Look at | Meaning |
| --- | --- |
| `docker compose ps` | All services up; `migrate` has exited with 0 |
| Overview → System | Runtime health, reported by the worker every 15 s. "Unhealthy: no worker has reported" means the worker is down. |
| `/readyz` on the API | The database is reachable and migrated |

## Logs and metrics

Logs are JSON on stdout: `docker compose logs -f worker`. Each line of one job or request shares a correlation ID, which the API also returns as
`X-Request-Id`.

Prometheus metrics: the API at `/metrics` with `WANGER_METRICS_TOKEN`; each worker on port 9100 inside the Compose network, without authentication.
Useful: `wanger_job_queue_depth`, `wanger_jobs_total{outcome="error"}`, `wanger_agent_failovers_total`, `wanger_agent_quota_failures_total`,
`wanger_workspace_failures_total`. No dashboards or alerts are included.

## Backup

```sh
./scripts/backup.sh /safe/place
```

Example for cron, daily with 14 days kept:

```
15 3 * * * cd /opt/wanger-cloud && ./scripts/backup.sh /var/backups/wanger && find /var/backups/wanger -name 'wanger-*.dump' -mtime +14 -delete
```

Copy the dumps to another machine. **Not included:** the encryption keys, workspace volumes (unpublished files) and the demo repositories in the
`data` volume. Code that matters belongs in GitHub.

## Restore

```sh
./scripts/restore.sh wanger-….dump --replace-all-data
```

On a new machine: put the old `.env` back first, run `docker compose up -d --wait`, then restore. Workspaces whose volumes are gone fail with an
error; delete them and create new ones.

## Problems

| Symptom | Action |
| --- | --- |
| Task waits for an agent | Open the run. Check quota, health and permissions of the agents, or assign one. |
| Agent is unhealthy | Replace its key, then *Check now* |
| Everything stays queued | Is the worker running? `docker compose logs worker` |
| "Docker is not reachable" | `DOCKER_GID` must equal `stat -c %g /var/run/docker.sock`, then `docker compose up -d` |
| Execution is `UNKNOWN` | The worker died during it. Look at the workspace, then run it again if that is safe. |
| Disk is full | Delete unused workspaces; lower `WANGER_LOG_RETENTION_DAYS`; `docker image prune` |
| Forgotten password | `docker compose run --rm api python -m app.cli reset-password EMAIL` |
| Encryption keys lost | Stored tokens cannot be recovered. Set a new key, connect everything again. |

Stopping the worker is safe: it finishes running work for up to 60 seconds, and the rest is recovered at the next start.
