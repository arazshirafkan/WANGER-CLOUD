# Security

Threats and their treatment are in the [threat model](THREAT_MODEL.md). No external review or penetration test has been done.

## Controls

| Area | Control |
| --- | --- |
| Passwords | Argon2id, at least 12 characters, same answer and timing for unknown accounts |
| Sessions | Random token stored as a digest; cookie is `HttpOnly`, `SameSite=Strict`, `Secure` in production; 12 h; changing the password ends other sessions |
| CSRF | Writes with a cookie also need the `X-Wanger-Client` header |
| Registration | Only the first account may register; others need a one-time invitation bound to their email |
| Authorization | Role permissions checked on the server for every request; resources of other organizations answer "not found" |
| Credentials | AES-256-GCM, bound to their row, versioned keys, never returned by the API or given to agents and workspaces |
| Agents | No shell, no tokens, no platform access; output is checked for path, permission and secrets before use |
| Workspaces | Hardened containers without network, see [Workspaces](WORKSPACES.md#docker-runtime) |
| Git | Runs only on trusted clones; the token is passed outside the command line; no force-push; an existing branch is never overwritten |
| Publishing | Push must be enabled on the connection, the change approved, and the request confirmed. Independent approval can be required. |
| Webhooks | HMAC signature and replay check |
| Outgoing requests | AI hosts only from the operator's list, HTTPS when a key is sent |
| Logs | Known credentials and common secret formats are masked before storing |
| Browser | Strict content security policy, no framing, no third-party resources |
| Limits | Rate limits, body size, output size, workspaces, parallel executions, queued tasks |
| Supply chain | Lockfiles, `pip-audit`, `npm audit`, secret scan and pinned actions in CI |

## Roles

| | Viewer | Reviewer | Developer | Admin | Owner |
| --- | :-: | :-: | :-: | :-: | :-: |
| Read projects, tasks, logs | ✓ | ✓ | ✓ | ✓ | ✓ |
| Comment, approve or reject | | ✓ | ✓ | ✓ | ✓ |
| Create projects, workspaces, tasks; run commands; publish | | | ✓ | ✓ | ✓ |
| Agents, repositories, people, limits, audit log | | | | ✓ | ✓ |
| Appoint or remove owners | | | | | ✓ |

A project role replaces the organization role in that project. Restricted projects are hidden from everyone without one,
except admins and owners.

## Encryption keys

`WANGER_ENCRYPTION_KEYS` holds `version:key` pairs, newest first. To rotate:

1. `docker compose run --rm api python -m app.cli generate-key v2`
2. Put the result **before** the old one, separated by a comma, and restart.
3. `docker compose run --rm api python -m app.cli rotate-credentials`
4. Remove the old key after the last backup that needs it has expired.

## If something leaks

1. Revoke the token at GitHub or the AI provider first.
2. Disconnect it in Settings, which destroys the stored copy.
3. Check the audit log.
4. If `.env` leaked, rotate the encryption keys and the database password and replace **all** stored credentials.

Report vulnerabilities privately to the repository owner, not in a public issue.
