# Product requirements

Condensed from the product brief. Status per item is in the [roadmap](IMPLEMENTATION_ROADMAP.md).

## Purpose

Development should not stop because one AI provider's quota is used up, and should not depend on one cloud.
Wanger Cloud keeps the project context, assigns work to whichever compatible agent is available, and runs
commands in isolated workspaces.

## Principles

- **GitHub is the source of truth.** The platform never overwrites a branch, never force-pushes, never merges.
- **A person decides.** Publishing needs an approval and then a separate confirmed action.
- **Free by default.** Nothing that may cost money runs without two explicit opt-ins.
- **No fake integrations.** A provider that is not connected is shown as blocked, with the reason.
- **Provider independence.** Agents, repositories and runtimes sit behind small interfaces.
- **Low resource use.** Idle workspaces cost disk only.

## Users

| Role | Needs |
| --- | --- |
| Owner, admin | Connect repositories, register agents, manage people and limits, read the audit log |
| Developer | Create projects, workspaces and tasks, run commands, decide on and publish changes |
| Reviewer | Decide on changes and comment |
| Viewer | Follow progress |

## Requirements

1. Accounts, organizations, roles, invitations, restricted projects, separation between organizations.
2. Repository connection with minimal scopes; branches, commits, pull requests and check results.
3. Workspaces with a lifecycle, resource limits, idle stop and templates.
4. Agent registry: capabilities, permissions, health, quota, cost, data boundary.
5. Orchestration: dependencies, retries, failure categories, handover, waiting, resume, cancel.
6. Project context shared with every agent, editable, exportable, clearable.
7. Live logs, results, resource use, usage statistics, notifications, audit log.
8. English and Persian, right-to-left layout, light and dark, phone to desktop.
9. Local operation with mocks and no paid service.

## Out of scope for the first version

Automatic merging or deployment, billing, a browser IDE, other Wanger products (no API contract is known).
