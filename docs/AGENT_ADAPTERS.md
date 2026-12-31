# Agent adapters

Code: `backend/app/agents`

## Available

| Adapter | State | Notes |
| --- | --- | --- |
| `mock` | Works, tested | Free and offline. Fixed answers. Can simulate quota, rate-limit, timeout, authentication and other failures. |
| `openai-compatible` | Implemented, tested against simulated HTTP answers only. **Never run against a real server.** | For Ollama, vLLM, llama.cpp and hosted services with the chat-completions protocol. |

Command-line agents (Claude Code, Codex, Gemini CLI and others) are not integrated.

## Contract

```python
class AgentAdapter(Protocol):
    def declaration(self) -> AdapterDeclaration: ...
    def validate(self, config: AgentConfig) -> None: ...
    def check(self, config: AgentConfig) -> tuple[bool, str]: ...
    def execute(self, config: AgentConfig, request: AgentRequest, ...) -> AgentResult: ...
```

The declaration states capabilities, authentication, limits, timeout, retry and cancel behaviour, data boundary and cost.
Failures are raised as `AgentError(category, message, retry_at)`; the category drives the
[orchestrator's reaction](ORCHESTRATION.md#failures).

An agent receives the task, project context, earlier results, feedback and readable text files, cut to its context limit.
Files that look like secrets are withheld and listed by name only.

It returns only this JSON. Unknown fields are refused:

```json
{"summary": "", "plan": [], "files": [{"path": "", "content": ""}], "findings": [{"severity": "", "message": ""}], "verdict": "approve"}
```

## Adding an adapter

1. Implement the contract in a new module and add it to `registry.py`.
2. Map every provider error to a category. Never put the credential in a message.
3. Test with a fake transport. Tests must not call a real provider.
4. Declare unknown values as unknown, above all cost and remaining quota.

## Connecting an OpenAI-compatible server

1. Operator: `WANGER_AGENT_ALLOWED_HOSTS=["localhost:11434"]` (host and port exactly as in the URL).
2. Admin: *Agents → Add agent*, enter the address ending in `/v1` and the model.
3. For anything not free, the operator also sets `WANGER_ALLOW_PAID_PROVIDERS=true` and the admin confirms the cost.
4. For code to leave the deployment, the project must allow outside agents.

An API key is only ever sent over HTTPS (or to localhost).
