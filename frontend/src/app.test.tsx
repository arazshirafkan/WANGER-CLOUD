import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { MemoryRouter } from "react-router";
import { beforeEach, expect, test, vi } from "vitest";
import { Root } from "./app";
import { errors, fa } from "./fa";
import { stages } from "./flow";
import { I18nProvider, type Locale } from "./i18n";
import { isMoving, shellLine, toArgv, type Step } from "./api";

type Reply = unknown | ((body: unknown) => unknown);
class Failure { constructor(public status: number, public code: string, public message = "", public fields: unknown[] = []) {} }

const ALL = ["project.create", "project.manage", "repository.connect", "task.write", "task.comment", "workspace.write", "workspace.exec", "workspace.manage", "agent.manage", "approval.decide", "repository.publish", "member.manage", "org.manage", "audit.read", "context.write"];
const me = (permissions = ALL, locale: Locale = "en") => ({
  user: { id: "u1", email: "a@example.com", display_name: "Ada", locale },
  memberships: [{ organization_id: "o1", organization_name: "Team", role: "owner", permissions }],
});
const resources = {
  workspaces: { used: 1, limit: 10 }, executions: { used: 0, limit: 4 }, disk_bytes: 2048,
  limits: { max_queued_tasks: 50, max_command_timeout: 900, max_output_bytes: 1024, idle_stop_after_minutes: 60, log_retention_days: 30, allow_paid_providers: false, allow_workspace_egress: false },
};
const project = { id: "p1", name: "Demo", description: "", visibility: "organization", repository: null, branch: "main", test_command: [], allow_external_agents: false, created_at: "2026-01-01T00:00:00Z" };
const usage = { totals: { executions: 0, failed: 0, duration_ms: 0, cpu_seconds: 0, peak_memory_bytes: null, input_tokens: 0, output_tokens: 0, estimated_cost_usd: 0, unpriced_executions: 0 }, daily: [], by_agent: [], by_project: [] };

let routes: Record<string, Reply>;
let sent: { method: string; path: string; body: unknown; headers: Record<string, string> }[];

beforeEach(() => {
  sent = [];
  routes = { "/auth/me": me(), "/resources": resources, "/usage": usage, "/auth/config": { needs_first_account: false, open_registration: false }, "/organization": { name: "Team", require_independent_approval: false }, "/agents/adapters": { adapters: [], categories: {}, paid_providers_allowed: false } };
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const path = url.replace("/api/v1", "").split("?")[0]!;
    const method = init.method ?? "GET";
    const body = init.body ? JSON.parse(String(init.body)) : undefined;
    if (method !== "GET") sent.push({ method, path, body, headers: init.headers as Record<string, string> });
    const route = routes[`${method} ${path}`] ?? (method === "GET" ? routes[path] : undefined);
    const reply = typeof route === "function" ? route(body) : (route ?? (method === "GET" ? [] : {}));
    if (reply instanceof Failure) return new Response(JSON.stringify({ error: { code: reply.code, message: reply.message, details: { fields: reply.fields } } }), { status: reply.status });
    return new Response(JSON.stringify(reply), { status: 200 });
  });
});

const show = (path = "/", locale: Locale = "en") => {
  if (locale === "fa") localStorage.setItem("wanger.locale", "fa");
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <I18nProvider><MemoryRouter initialEntries={[path]}><Root /></MemoryRouter></I18nProvider>
    </QueryClientProvider>,
  );
};

test("the menu leads to every page and marks the current one", async () => {
  const user = userEvent.setup();
  show();
  const nav = await screen.findByRole("navigation", { name: "Main" });
  for (const name of ["Projects", "Tasks", "Workspaces", "Agents", "Executions", "Usage", "Settings"]) {
    await user.click(within(nav).getByRole("link", { name }));
    expect(await screen.findByRole("heading", { level: 1, name })).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name })).toHaveAttribute("aria-current", "page");
  }
});

test("an unknown address says so", async () => {
  show("/nowhere");
  expect(await screen.findByText("This page does not exist")).toBeInTheDocument();
});

test("without a session only the sign-in form is shown, and a wrong password keeps the form", async () => {
  const user = userEvent.setup();
  routes["/auth/me"] = new Failure(401, "unauthenticated");
  routes["POST /auth/login"] = new Failure(401, "invalid_credentials", "Email or password is wrong");
  show();
  await user.type(await screen.findByLabelText("Email"), "a@example.com");
  await user.type(screen.getByLabelText("Password"), "nope");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Email or password is wrong");
  expect(screen.getByLabelText("Email")).toHaveValue("a@example.com");
  expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
  expect(sent[0]!.headers["X-Wanger-Client"]).toBe("web");
});

test("the first visitor registers instead of signing in, with a password rule", async () => {
  routes["/auth/me"] = new Failure(401, "unauthenticated");
  routes["/auth/config"] = { needs_first_account: true, open_registration: false };
  show();
  expect(await screen.findByRole("heading", { name: "Create the first account" })).toBeInTheDocument();
  expect(screen.getByLabelText("Password")).toHaveAttribute("minlength", "12");
  expect(screen.getByLabelText("Organization name")).toBeRequired();
});

test("loading, empty, error and content are four different states", async () => {
  const user = userEvent.setup();
  let release = () => {};
  const original = fetch;
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    if (url.endsWith("/projects")) await new Promise<void>((r) => { release = r; });
    return original(url, init);
  });
  show("/projects");
  expect(await screen.findByRole("status", { name: "Loading" })).toBeInTheDocument();
  await waitFor(() => release());
  vi.stubGlobal("fetch", original);
  release();
  expect(await screen.findByText("No projects yet")).toBeInTheDocument();

  document.body.innerHTML = "";
  routes["/projects"] = new Failure(500, "internal_error", "Something broke");
  show("/projects");
  expect(await screen.findByRole("alert")).toHaveTextContent("Something broke");
  routes["/projects"] = [project];
  await user.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("link", { name: /Demo/ })).toHaveAttribute("href", "/projects/p1");
});

test("an unreachable server is explained", async () => {
  vi.stubGlobal("fetch", async () => { throw new TypeError("failed"); });
  show();
  expect(await screen.findByRole("alert")).toHaveTextContent("The server cannot be reached");
});

test("the project form checks its input, sends it and shows field errors from the server", async () => {
  const user = userEvent.setup();
  routes["/repositories"] = [{ id: "r1", connection_id: "c1", full_name: "demo/x", default_branch: "main", private: false }];
  routes["POST /projects"] = new Failure(422, "validation_failed", "", [{ field: "branch", reason: "not a valid branch" }]);
  show("/projects");
  await user.click(await screen.findByRole("button", { name: "New project" }));
  const form = screen.getByRole("dialog", { name: "New project" });
  await user.click(within(form).getByRole("button", { name: "Create project" }));
  expect(sent).toHaveLength(0);
  expect(within(form).getByLabelText("Name")).toBeInvalid();
  await user.type(within(form).getByLabelText("Name"), "Site");
  await user.type(within(form).getByLabelText("Test command"), "npm test && npm run lint");
  await user.click(within(form).getByRole("button", { name: "Create project" }));
  expect(await within(form).findByRole("alert")).toHaveTextContent("Some fields are not valid: branch (not a valid branch)");
  expect(sent[0]).toMatchObject({ method: "POST", path: "/projects", body: { name: "Site", repository_id: "r1", test_command: ["sh", "-c", "npm test && npm run lint"], allow_external_agents: false } });
  expect(sent[0]!.headers["X-Organization-Id"]).toBe("o1");
});

test("a read-only role sees no actions it cannot take", async () => {
  routes["/auth/me"] = me([]);
  routes["/projects/p1"] = project;
  routes["/projects/p1/context"] = { objective: "", decisions: [], blockers: [], file_references: [], history: [] };
  show("/projects/p1");
  expect(await screen.findByRole("heading", { name: "Demo" })).toBeInTheDocument();
  for (const name of ["Edit", "Archive", "New task", "New workspace"]) expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
});

test("a destructive action asks first", async () => {
  const user = userEvent.setup();
  routes["/projects/p1"] = project;
  routes["/projects/p1/context"] = { objective: "", decisions: [], blockers: [], file_references: [], history: [] };
  show("/projects/p1");
  await user.click(await screen.findByRole("button", { name: "Archive" }));
  await user.click(screen.getByRole("button", { name: "Keep it" }));
  expect(sent).toHaveLength(0);
  await user.click(screen.getByRole("button", { name: "Archive" }));
  await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Archive" }));
  await waitFor(() => expect(sent[0]).toMatchObject({ method: "POST", path: "/projects/p1/archive" }));
});

const step = (key: string, status: string, depends_on: string[] = [], extra = {}): Step => ({ id: key, key, kind: "agent", depends_on, category: key, status, agent_id: null, agent_name: null, attempts: 0, error_category: null, error_message: "", data: {}, result: null, started_at: null, finished_at: null, ...extra });
const run = {
  id: "r1", task_id: "t1", task_title: "Fix it", project_id: "p1", workspace_id: null, number: 1, workflow: "standard", status: "WAITING_FOR_APPROVAL",
  error_category: null, error_message: "", fix_cycles: 0, degraded: [], created_at: "2026-01-01T00:00:00Z", finished_at: null, pull_request: null,
  steps: [
    step("development", "SUCCEEDED", [], { agent_name: "second", data: { handoffs: [{ from: "first", to: "second", reason: "QUOTA_EXHAUSTED", degraded: [] }] } }),
    step("approval", "WAITING_FOR_APPROVAL", ["development"]),
  ],
};

test("a run shows the handover and the change, and sends the decision", async () => {
  const user = userEvent.setup();
  routes["/orchestration/runs/r1"] = run;
  routes["/tasks/t1"] = { id: "t1", status: "WAITING_FOR_APPROVAL", latest_run_id: "r1" };
  routes["/tasks/t1/events"] = [{ id: "e1", step_id: null, created_at: "2026-01-01T00:00:00Z", kind: "agent_handoff", message: "", data: { from_agent: "first", to_agent: "second", reason: "QUOTA_EXHAUSTED" } }];
  const approval = { id: "a1", kind: "change", status: "PENDING", run_id: "r1", step_id: "approval", title: "x", comment: "", created_at: "2026-01-01T00:00:00Z", patch: "diff --git a/x b/x\n+new line\n-old line", patch_sha256: "0", details: { files: ["x"], added: 1, removed: 1, tests: "passed" } };
  routes["/approvals"] = [approval];
  routes["/approvals/a1"] = approval;
  show("/runs/r1");
  expect(await screen.findByText("first handed over to second: Quota exhausted")).toBeInTheDocument();
  expect(await screen.findByRole("region", { name: "Change" })).toHaveTextContent("+new line");
  expect(screen.queryByRole("button", { name: "Create pull request" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Request changes" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Approve" }));
  await waitFor(() => expect(sent[0]).toMatchObject({ path: "/approvals/a1", body: { decision: "approve", comment: "" } }));
});

test("hostile text from an agent is shown as text", async () => {
  routes["/orchestration/runs/r1"] = { ...run, task_title: "<img src=x onerror=alert(1)>" };
  routes["/tasks/t1"] = { id: "t1", status: "RUNNING" };
  show("/runs/r1");
  expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("<img src=x onerror=alert(1)>");
  expect(document.querySelector("img[src=x]")).toBeNull();
});

test("switching to Persian turns the page around and is saved", async () => {
  const user = userEvent.setup();
  show();
  await user.click(await screen.findByRole("button", { name: "فارسی" }));
  expect(document.documentElement).toHaveAttribute("dir", "rtl");
  expect(document.documentElement).toHaveAttribute("lang", "fa");
  expect(screen.getByRole("link", { name: "پروژه‌ها" })).toBeInTheDocument();
  expect(sent[0]).toMatchObject({ method: "PATCH", path: "/auth/me", body: { locale: "fa" } });
  await user.click(screen.getByRole("button", { name: "English" }));
  expect(document.documentElement).toHaveAttribute("dir", "ltr");
});

test("the account language is used until another one is picked in this browser", async () => {
  routes["/auth/me"] = me(ALL, "fa");
  show();
  expect(await screen.findByRole("button", { name: "English" })).toBeInTheDocument();
});

test.each(["en", "fa"] as const)("main screens have no accessibility violations (%s)", async (locale) => {
  for (const path of ["/", "/projects", "/tasks", "/agents", "/settings", "/usage"]) {
    const { container, unmount } = show(path, locale);
    await screen.findByRole("heading", { level: 1 });
    await waitFor(() => expect(container.querySelector('[role="status"][aria-label]')).toBeNull());
    // jsdom has no layout, so contrast is checked in the browser tests.
    const result = await axe.run(container, { rules: { "color-contrast": { enabled: false }, region: { enabled: false } } });
    expect(result.violations.map((v) => `${path} ${v.id}`)).toEqual([]);
    unmount();
  }
}, 30_000);

test("translations keep their placeholders and are really Persian", () => {
  const holes = (s: string) => (s.match(/\{\w+\}/g) ?? []).sort();
  for (const [en, text] of Object.entries(fa)) {
    expect(holes(text), en).toEqual(holes(en));
    expect(text, en).toMatch(/[\u0600-\u06ff]/);
  }
  for (const [code, text] of Object.entries(errors)) expect(text.fa, code).toMatch(/[\u0600-\u06ff]/);
});

test("steps with the same dependencies share a stop", () => {
  const steps = [step("a", "PENDING"), step("b", "PENDING", ["a"]), step("c", "PENDING", ["a"]), step("d", "PENDING", ["b", "c"])];
  expect(stages(steps).map((g) => g.map((s) => s.key))).toEqual([["a"], ["b", "c"], ["d"]]);
});

test("command lines survive the round trip", () => {
  expect(shellLine(toArgv("ls && pwd"))).toBe("ls && pwd");
  expect(toArgv("  ")).toEqual([]);
  expect(shellLine(["python3", "-m", "unittest"])).toBe("python3 -m unittest");
  expect(isMoving("RUNNING")).toBe(true);
  expect(isMoving("SUCCEEDED")).toBe(false);
});
