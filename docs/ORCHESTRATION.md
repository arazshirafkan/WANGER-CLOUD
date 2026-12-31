# Orchestration

Code: `backend/app/services/{workflows,selection,step_context,orchestrator}.py`

## Workflows

| Workflow | Steps |
| --- | --- |
| `standard` | architecture → development → testing → review and security (in parallel) → approval |
| `quick` | development → testing → approval |
| `documentation` | documentation → review → approval |

A task creates a **run**, a run has **steps**. The step list is fixed per workflow. The architecture agent writes a plan
that later agents receive; it does not create additional tasks.

## Step types

- **agent**: calls an agent and, if it may write, applies the proposed files.
- **test**: runs the project's test command in the workspace, then asks an agent to analyse the output. The exit code
  decides. Without a test command the result is "not configured" and is shown to the reviewer.
- **approval**: stores the patch and waits for a person.

## Choosing an agent

Never relaxed: required capabilities, required permissions, the project's rule on outside agents, the cost rule, enabled,
healthy, quota left, daily limit, not already failed on this step.

Then ranked: assigned by the user → same data boundary as the previous agent → matching category → preferred capabilities →
priority. If the choice is weaker than ideal, the run lists it under **Reduced capability**.

## Failures

| Category | Reaction |
| --- | --- |
| `QUOTA_EXHAUSTED` | Agent paused until the reset time (or 60 minutes if unknown), another agent continues |
| `RATE_LIMITED`, `TIMEOUT`, `AGENT_UNAVAILABLE`, `INFRASTRUCTURE`, `INVALID_OUTPUT` | Same agent again with exponential back-off and jitter, up to 3 times, then another agent. `Retry-After` is honoured. |
| `AUTHENTICATION` | Agent marked unhealthy, another agent continues |
| `CONTEXT_LIMIT` | Another agent continues |
| `TEST_FAILED`, `CHANGES_REQUESTED` | Back to the developer once with the output, then the run fails |
| `SECURITY_REJECTED` | The task is blocked. No automatic retry. |

A step ends after 8 attempts in total. Limits are never evaded: a paused agent is not called until its pause ends.

## Handover

1. Everything finished so far is stored: step results in the database, files in the workspace.
2. The next agent gets the same task, plan, context and current files.
3. The handover, its reason and any reduced capability are recorded and shown.
4. Going from an inside agent to one **outside this deployment** needs a person's approval first.
5. With no compatible agent the run becomes `WAITING_FOR_AGENT`. The worker checks again every 15 seconds; a person can
   also assign an agent.

## Controls

Cancel (an agent answer that arrives later is discarded), resume (keeps finished steps), start over, manual assignment,
task dependencies (cycles are refused), priorities 0–4, and idempotency keys on task creation.

## Settings

`WANGER_MAX_ATTEMPTS_PER_AGENT`, `WANGER_MAX_ATTEMPTS_PER_STEP`, `WANGER_MAX_FIX_CYCLES`, `WANGER_RETRY_BASE_SECONDS`,
`WANGER_RETRY_MAX_SECONDS`, `WANGER_UNKNOWN_QUOTA_COOLDOWN_MINUTES`.
