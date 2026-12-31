# Architecture

A modular monolith: one Python code base run as two processes, plus PostgreSQL and a static web app.

```
Browser ── nginx (static app, /api proxy)
              │
              ▼
           API (FastAPI) ──────────┐
              │ reads/writes       │ GitHub REST (reads, publishing)
              ▼                    ▼
        PostgreSQL ◄──── Worker ── AI providers
        (data + job queue)  │
                            └───── Docker: one volume per workspace,
                                   one container per command
```

| Part | Code | Responsibility |
| --- | --- | --- |
| API | `backend/app/api` | Authentication, authorization, validation. Saves state and queues jobs. Never runs commands. |
| Worker | `backend/app/worker.py` | Claims jobs, calls agents, runs commands, housekeeping. The only process with Docker access. |
| Services | `backend/app/services` | Workspaces, executions, orchestration, agent selection, retention |
| Agents | `backend/app/agents` | Adapter interface, mock, OpenAI-compatible |
| Runtimes | `backend/app/runtime` | Docker, local, and declared-only cloud backends |
| GitHub | `backend/app/github` | REST client, mock, and all Git operations |
| Web | `frontend/src` | React single-page app |

## Decisions

**PostgreSQL is also the queue; there is no Redis.** Jobs and the state they change commit in one transaction, so
a crash cannot leave one without the other. Workers claim with `FOR UPDATE SKIP LOCKED` and hold a lease with a
heartbeat. Every write a job makes checks its lease token, so a worker that lost its lease cannot record a result.

**Agents propose, the platform acts.** An agent returns JSON (`AgentOutput`: summary, plan, files, findings,
verdict). It has no shell, token or network path into the platform. The orchestrator validates paths,
permissions and secrets, then applies the files. Prompt injection can therefore at worst produce a bad proposal,
which tests, reviews and a person still see.

**Git never runs inside a workspace.** Files from a workspace are laid over a fresh clone and the diff is taken
there. A manipulated `.git` directory, hook or attribute has no effect.

**What is approved is what is published.** The patch is stored with its SHA-256. Publishing applies those bytes
to the base commit; later workspace changes are not included.

**One container per command.** Nothing runs between commands, so idle workspaces use no CPU or memory. The price is
that there are no long-running dev servers.

**Blocking code and threads.** Both processes are synchronous. At the intended scale of tens of users this is
simpler and sufficient.

## Consistency

- State machines live in `app/states.py`. Unlisted transitions raise a conflict.
- State is saved before each external call. After a crash an agent step is repeated; a user's command is not, and
  is marked `UNKNOWN` instead.
- One job owns a workspace at a time, using a lock tied to its lease.

## Scaling

Add workers by starting more worker processes against the same database and Docker host. Several Docker hosts are not
supported yet because a workspace volume lives on one host. API replicas work, but each counts rate limits by itself.
