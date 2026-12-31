# API

Base path `/api/v1`. The exact schema is generated from the code: `/api/v1/openapi.json`, with a browser at `/api/docs`. Both are off when
`WANGER_ENVIRONMENT=production`.

## Conventions

- **Browser:** session cookie plus the header `X-Wanger-Client: web` on writes.
- **Scripts:** `POST /auth/login` with `"token": true`, then `Authorization: Bearer <token>`.
- **Organization:** `X-Organization-Id`, needed only when you belong to several.
- **Errors:** `{"error": {"code": "...", "message": "...", "details": {}}}`. Codes are stable, messages are not.
- **404** also means "you may not know this exists". **409** means the current state does not allow it. **429** means a limit was reached.
- Longer work returns at once; read the resource again to follow it.

## Endpoints

| Area | Endpoints |
| --- | --- |
| Session | `GET /auth/config` · `POST /auth/{register,login,logout,password}` · `GET, PATCH /auth/me` |
| Organization | `GET, PATCH /organization` · `GET /organization/members` · `PATCH, DELETE /organization/members/{id}` · `POST /organization/invitations` · `GET /audit` · `GET /notifications` · `POST /notifications/read` |
| Projects | `GET, POST /projects` · `GET, PATCH /projects/{id}` · `POST …/archive` · `GET, PUT …/members` · `DELETE …/members/{user}` · `GET, PATCH …/context` · `DELETE …/context/history` · `GET …/export` |
| Repositories | `GET, POST /repositories` · `GET, POST /repositories/connections` · `PATCH, DELETE …/{id}` · `GET …/{id}/available` · `POST …/{id}/webhook` · `GET /projects/{id}/repository/{branches,commits,pulls,ci}` · `POST /webhooks/github/{connection}` |
| Workspaces | `GET /templates` · `GET, POST /workspaces` · `GET, PATCH, DELETE /workspaces/{id}` · `POST …/{start,stop,restart,commands}` · `GET …/events` |
| Tasks | `GET, POST /tasks` · `GET, PATCH /tasks/{id}` · `POST …/{submit,cancel,retry,comments}` · `GET …/events` |
| Orchestration | `GET /orchestration/workflows` · `GET /orchestration/runs[/{id}]` · `POST /orchestration/runs/{id}/steps/{step}/assign` · `POST /orchestration/runs/{id}/pull-request` |
| Approvals | `GET /approvals[/{id}]` · `POST /approvals/{id}` |
| Executions | `GET /executions[/{id}]` · `GET /executions/{id}/logs` · `POST /executions/{id}/cancel` |
| Agents | `GET, POST /agents` · `GET, PATCH, DELETE /agents/{id}` · `POST /agents/{id}/health` · `GET /agents/adapters` |
| System | `GET /overview` · `GET /providers` · `GET /providers/{id}/health` · `GET /usage` · `GET /resources` |

Outside the base path: `/healthz` (process runs), `/readyz` (database usable), `/metrics` (needs the metrics token). The bundled web server does
not expose the last two.

## Example

```sh
api=http://localhost:8000/api/v1
token=$(curl -s $api/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"…","token":true}' | jq -r .token)
curl -s $api/tasks -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
  -d '{"project_id":"…","workspace_id":"…","title":"Add a farewell function","workflow":"standard","submit":true}'
```
