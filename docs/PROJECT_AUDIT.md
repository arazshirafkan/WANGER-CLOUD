# Project audit

Audit date: 2026-12-31 (UTC). Audited **before** any code was written.

## Evidence

| Check | Result |
| --- | --- |
| `git log --all` | No commits |
| `git branch -a` | No local or remote branches |
| Working tree | Empty except `.git` |
| GitHub API: repository | `size: 0`, `language: null`, `default_branch: main` (not created yet), **visibility: public** |
| GitHub API: branches, pull requests, workflows | None |

## State at audit time

The repository was empty. For every item the audit was asked to cover (architecture, languages, frameworks,
entry points, UI, backend, schema, authentication, GitHub/cloud/agent integrations, deployment, CI/CD, tests,
documentation, security controls) the answer was the same: **nothing existed**. There was no existing
functionality to preserve, so the reference architecture in the product brief was adopted.

## Risks identified

| Area | Risk | Response |
| --- | --- | --- |
| Security | The repository is public. Anything committed is world-readable. | No infrastructure addresses, credentials or internal details in code or docs. CI scans for secrets. Decide on visibility before adding internal material. |
| Architecture | AI output and repository content are untrusted, yet the product executes them. | Agents return *proposals*; the platform validates and applies them inside isolated containers. |
| Architecture | Docker API access is root-equivalent on its host. | Only the worker has it, never a workload and never the public API. Run the worker on a dedicated host. |
| Dependencies | No lockfiles, no pinned versions. | `uv.lock` and `package-lock.json` are committed and used by CI. |
| Deployment | No target exists. The existing Wanger production server is off limits without approval. | Local Docker Compose only. No cloud resource was created, inspected or changed. |
| Cost | Provider pricing and free tiers change and may bill silently. | Paid agents are refused unless the operator and the registering user both opt in. |

## Blockers

These need a decision, account or credential from the owner:

1. GitHub App registration (app ID, private key), for OAuth/App authorization.
2. Any real AI provider credential.
3. Google Cloud and OCI account linking.
4. Read-only access to the existing production server, to inspect its current capacity.
5. A hosting target, domain and production secrets.

## Recommended order

Foundation → identity and tenancy → GitHub → workspaces → agents → orchestration and failover → dashboard →
hardening. Progress is tracked in [IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md).
