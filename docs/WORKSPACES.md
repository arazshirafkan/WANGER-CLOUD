# Workspaces

A workspace is an isolated copy of one branch. Code: `backend/app/services/workspaces.py`, `backend/app/runtime`.

## Lifecycle

```
CREATING → READY ⇄ RUNNING        READY → IDLE (15 min) → STOPPED (60 min)
READY/IDLE → STOPPING → STOPPED → READY      any resting state → DELETING → DELETED      errors → FAILED (with reason)
```

Workspaces used by an active task are neither stopped nor deleted.

## Docker runtime

| Control | Value |
| --- | --- |
| Storage | One named volume per workspace, `wanger-ws-<id>` |
| Process | One container per command, removed afterwards |
| User | 10001, not root; all capabilities dropped; `no-new-privileges` |
| File system | Read-only root; `/workspace` and a 256 MB `/tmp` are writable |
| Network | None. Outbound only if the operator sets `WANGER_ALLOW_WORKSPACE_EGRESS` **and** an admin enables it per workspace. It is then unrestricted, including private networks the host can reach. |
| Limits | CPU, memory without swap, process count, time (120 s default, 900 s maximum), output (256 KB) |
| Host access | No socket, no host directories |

Disk is measured but not capped.

## Local runtime

Runs commands as the worker's own user, with **no isolation**. For development only, off by default, refused when
`WANGER_ENVIRONMENT=production`.

## Commands

Each command is a new process in `/workspace/repo`. Files persist; environment changes and background programs do not.
There is no interactive terminal. A command containing a recognisable secret is refused.

## Templates

Versioned rows in `workspace_templates`, seeded from `app/services/templates.py`. A workspace keeps its template version.
Most packages need outbound network to install; without it use an image that already contains them.
