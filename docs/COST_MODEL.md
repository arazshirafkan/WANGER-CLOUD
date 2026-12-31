# Cost model

Running this costs **nothing beyond the machine it runs on**, unless someone turns on a paid option.

| Item | Cost |
| --- | --- |
| Software | Built from open-source components. No licences or subscriptions. |
| Mock agents, demo repository | Free, offline |
| Self-hosted model | Your hardware |
| Hosted AI provider | Billed by the provider. **Off** until the operator sets `WANGER_ALLOW_PAID_PROVIDERS` and an admin confirms it per agent. |
| GitHub | The API is free. Actions are free for public repositories; private ones have a monthly allowance. |
| Google Cloud Shell, OCI | Not connected. See [Cloud providers](CLOUD_PROVIDERS.md). |
| Domain, TLS | Domain price; certificates can be free |

## What keeps cost down

- Idle workspaces are only files on disk.
- Parallel executions, time and output are limited; logs are deleted after 30 days.
- Steps that finished are not repeated after a handover or a resume.
- A step makes at most 8 calls. A daily call limit can be set per agent.

## Calls per task

`standard` makes 5 agent calls without problems, `quick` 2, `documentation` 2. One round of corrections adds up to 4.

Cost shown in the app = tokens × the prices entered for the agent. Without prices it says "unknown cost" rather than zero. It is an estimate; the
provider's invoice counts. **There is no spending cap in money**: set one at the provider.
