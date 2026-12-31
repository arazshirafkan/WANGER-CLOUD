import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public fields: { field: string; reason: string }[] = [],
  ) {
    super(message);
  }
}

let organizationId = "";
export const setOrganization = (id: string) => {
  organizationId = id;
};

export async function api<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method: init.method ?? "GET",
      credentials: "same-origin",
      headers: {
        "X-Wanger-Client": "web",
        ...(init.body === undefined ? {} : { "Content-Type": "application/json" }),
        ...(organizationId ? { "X-Organization-Id": organizationId } : {}),
      },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
    });
  } catch {
    throw new ApiError(0, "network", "");
  }
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const error = data?.error ?? {};
    throw new ApiError(response.status, error.code ?? "unknown", error.message ?? "", error.details?.fields ?? []);
  }
  return data as T;
}

/** Poll quickly while something is moving, slowly otherwise. */
export function useGet<T>(path: string | null, poll?: number | ((data: T | undefined) => number)) {
  return useQuery<T, ApiError>({
    queryKey: [path],
    queryFn: () => api<T>(path!),
    enabled: path !== null,
    refetchInterval: typeof poll === "function" ? (q) => poll(q.state.data) : (poll ?? false),
  });
}

export function useSend<B = unknown, T = unknown>(path: string | ((body: B) => string), method = "POST") {
  const client = useQueryClient();
  return useMutation<T, ApiError, B>({
    mutationFn: (body) =>
      api<T>(typeof path === "function" ? path(body) : path, { method, body: method === "DELETE" ? undefined : (body ?? {}) }),
    // Not after an error: refetching the session would replace the sign-in form and lose its message.
    onSuccess: () => client.invalidateQueries(),
  });
}

export interface Me {
  user: { id: string; email: string; display_name: string; locale: "en" | "fa" };
  memberships: { organization_id: string; organization_name: string; role: string; permissions: string[] }[];
}
export interface Repository { id: string; connection_id: string; full_name: string; default_branch: string; private: boolean }
export interface Connection { id: string; provider: string; account_login: string; allow_push: boolean; status: string; last_checked_at: string | null }
export interface Project {
  id: string; name: string; description: string; visibility: string; repository: Repository | null; branch: string;
  test_command: string[]; allow_external_agents: boolean; created_at: string;
}
export interface Workspace {
  id: string; project_id: string; project_name: string; repository_name: string; template_name: string; owner_id: string | null;
  name: string; branch: string; base_commit: string; runtime: string; status: string; status_message: string;
  cpu_limit: number; memory_limit_mb: number; network_enabled: boolean; disk_bytes: number | null; active_seconds: number;
  last_activity_at: string; created_at: string;
}
export interface Agent {
  id: string; name: string; category: string; provider: string; model: string; capabilities: string[]; permissions: string[];
  data_boundary: string; billing: string; enabled: boolean; priority: number; health_status: string; health_message: string;
  quota_status: string; quota_exhausted_until: string | null; quota_message: string; last_execution_at: string | null;
  executions_today: number; daily_execution_limit: number | null; has_credential: boolean; timeout_seconds: number;
}
export interface Task {
  id: string; project_id: string; project_name: string; workspace_id: string | null; title: string; description: string;
  workflow: string; priority: number; status: string; status_reason: string; latest_run_id: string | null; created_at: string;
  depends_on: string[];
}
export interface Handoff { from: string; to: string; reason: string; degraded: string[] }
export interface Step {
  id: string; key: string; kind: string; depends_on: string[]; category: string; status: string; agent_id: string | null;
  agent_name: string | null; attempts: number; error_category: string | null; error_message: string;
  data: { handoffs?: Handoff[]; test?: { status: string; exit_code: number | null; output: string } };
  result: { summary?: string; plan?: string[]; files?: string[]; findings?: { severity: string; message: string }[] } | null;
  started_at: string | null; finished_at: string | null;
}
export interface Run {
  id: string; task_id: string; task_title: string; project_id: string; workspace_id: string | null; number: number;
  workflow: string; status: string; error_category: string | null; error_message: string; fix_cycles: number;
  degraded: string[]; created_at: string; finished_at: string | null; steps: Step[];
  pull_request: { number?: number; url?: string; branch: string } | null;
}
export interface Execution {
  id: string; kind: string; status: string; label: string; argv: string[]; workspace_id: string | null; run_id: string | null;
  exit_code: number | null; error_category: string | null; error_message: string; created_at: string; started_at: string | null;
  duration_ms: number | null; cpu_seconds: number | null; peak_memory_bytes: number | null; input_tokens: number | null;
  output_tokens: number | null; estimated_cost_usd: number | null; output: { summary?: string } | null;
}
export interface Log { id: number; created_at: string; stream: string; message: string }
export interface Approval {
  id: string; kind: string; status: string; run_id: string; step_id: string; title: string; comment: string; created_at: string;
  patch: string | null; patch_sha256: string | null;
  details: {
    files?: string[]; added?: number; removed?: number; tests?: string; privileged_paths?: string[]; degraded?: string[];
    agent?: string; risk?: string; reason?: string;
  };
}
export interface TaskEvent { id: string; step_id: string | null; created_at: string; kind: string; message: string; data: Record<string, unknown> }
export interface Provider {
  id: string; name: string; status: string; isolation: string; authentication: string; resource_limits: string; persistence: string;
  network: string; idle_timeout: string; pricing: string; free_tier: string; security_notes: string; blocked_reason: string;
}
export interface Template { id: string; slug: string; name: string; version: number; spec: { runtime_version: string; notes: string; suggested_test_command: string[] } }
export interface Resources {
  workspaces: { used: number; limit: number }; executions: { used: number; limit: number }; disk_bytes: number;
  limits: Record<string, number | boolean>;
}
export interface Usage {
  totals: {
    executions: number; failed: number; duration_ms: number; cpu_seconds: number; peak_memory_bytes: number | null;
    input_tokens: number; output_tokens: number; estimated_cost_usd: number; unpriced_executions: number;
  };
  daily: { date: string; agent: number; command: number }[];
  by_agent: { agent: string; executions: number; failed: number; quota_failures: number; average_ms: number }[];
  by_project: { project: string; executions: number; cpu_seconds: number }[];
}

const MOVING = new Set(["CREATING", "RUNNING", "STOPPING", "DELETING", "QUEUED"]);
export const isMoving = (status: string | undefined) => status !== undefined && MOVING.has(status);
export const shellLine = (argv: string[]) => (argv[0] === "sh" && argv[1] === "-c" ? (argv[2] ?? "") : argv.join(" "));
export const toArgv = (line: string) => (line.trim() ? ["sh", "-c", line.trim()] : []);
