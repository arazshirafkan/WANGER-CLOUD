# Known limitations

## Never tried with the real thing

- GitHub: the client is tested against simulated answers. No real account was connected.
- AI: the OpenAI-compatible adapter is tested against simulated answers. No real model was called, so prompt quality is unknown.
- Public deployment, TLS and any cloud.

## Missing

- GitHub App and OAuth sign-in; only fine-grained access tokens
- Command-line agents (Claude Code, Codex, Gemini CLI)
- Google Cloud Shell and OCI backends
- Splitting one task into several tasks automatically; workflows are fixed
- Interactive terminal, dev servers, previews
- Email delivery: invitations are links, password resets are an operator command
- Two-factor sign-in, single sign-on
- Connections to other Wanger products; no contract for them is known
- A spending cap in money

## Weak spots

- Containers share the host kernel; disk use per workspace is not capped.
- Outbound network, when allowed, is unrestricted.
- Secret detection works on patterns and misses unusual formats.
- Rate limits count per API process.
- After a crash an agent step is repeated, which a provider may bill twice.
- Remaining quota is unknown; only an observed "quota used up" is shown.
- One Docker host only.
- The repository has no licence file, so others have no right to use the code. The owner has to choose one.
- An approved change expires with its patch after 30 days.

## Interface

- Provider notes, notification titles, reduced-capability notes and rare server errors are English in the Persian interface.
- The browser's own form messages follow the browser language.
- Updates are polled every 1 to 10 seconds, not pushed.
- Tested in Chromium only. No test with a screen reader.
