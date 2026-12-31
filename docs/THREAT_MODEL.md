# Threat model

## Assets

Repository tokens and AI keys · private source code · the ability to push · the Docker host · customer separation · money at AI providers.

## Not trusted

Repository content, AI output, workspace programs, webhooks, users of other organizations, and members acting beyond their role.
Trusted: the operator, PostgreSQL, and the Docker host itself.

## Threats

| # | Threat | Treatment | Remaining risk |
| --- | --- | --- | --- |
| 1 | Text in a repository or task manipulates an agent (prompt injection) | Agents can only propose. Tests, two reviews and a person see the result. | A subtle malicious change can be approved by mistake |
| 2 | Program in a workspace escapes its container | No root, no capabilities, read-only root, no socket | Containers share the host kernel. Use a dedicated host; consider gVisor for untrusted users. |
| 3 | Code or data leaves through the network | No network by default; two opt-ins | With outbound on it is unrestricted, private networks included |
| 4 | Code is sent to an outside AI provider unexpectedly | Project opt-in; approval when a handover crosses the boundary; secret files withheld | Secrets with unusual names or formats are not recognised |
| 5 | Token theft | Encrypted, never in logs, workspaces or prompts | Someone controlling the worker or `.env` can read everything |
| 6 | One organization reads another's data | Filter on every query, tests for every main resource | Depends on application code only, no row-level security |
| 7 | Manipulated Git metadata runs code | Git never runs on workspace metadata | Bugs in Git itself; keep the image updated |
| 8 | Different code is published than was approved | Stored patch with checksum, applied to the recorded base | – |
| 9 | Change to CI files gains rights after a push | Marked in the approval | The reviewer has to notice |
| 10 | Server is made to call internal addresses (SSRF) | Host allowlist, no redirects to other hosts | An allowed host that is itself malicious |
| 11 | Runaway cost | Paid agents off, daily limits, bounded retries | After a crash an agent call may be repeated and billed twice |
| 12 | Guessed passwords | Rate limit, Argon2id | No second factor. The limit is per API process. |
| 13 | One user takes all resources | Limits per organization and container | Disk use per workspace is not capped |
| 14 | Compromised worker | Only it has Docker access; it accepts no connections except private metrics | Docker access equals root on the host |
