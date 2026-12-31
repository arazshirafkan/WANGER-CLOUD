import AxeBuilder from "axe-core";
import { expect, test, type Page } from "@playwright/test";

/**
 * The full product flow in a real browser against the real API, worker, database and Git. Agents and
 * the GitHub provider are mocks; the code change, the test run and the pushed branch are real.
 */
test.describe.configure({ mode: "serial" });

const EMAIL = "owner@example.com";
const PASSWORD = "a long test password";
const TASK = "Add a farewell function";
const shots = process.env.E2E_SCREENSHOTS;

let page: Page;
const problems: string[] = [];
const findings: string[] = [];

async function shot(name: string) {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png`, fullPage: true });
}

/** Every screen must pass axe and must not scroll sideways. */
async function inspect(name: string) {
  await page.evaluate(AxeBuilder.source);
  const violations = await page.evaluate(async () => {
    const result = await (window as unknown as { axe: typeof AxeBuilder }).axe.run(document, { runOnly: ["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"] });
    return result.violations.map((v) => `${v.id}: ${v.nodes.map((n) => `${n.target} ${n.any[0]?.message ?? ""}`).slice(0, 3).join(" | ")}`);
  });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  await shot(name);
  // Collected and asserted in the last test, so one finding does not hide the others.
  for (const v of violations) findings.push(`${name}: ${v}`);
  if (overflow > 0) findings.push(`${name}: scrolls sideways by ${overflow}px`);
}

const menu = (name: string) => page.getByRole("navigation").getByRole("link", { name });

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage();
  page.on("pageerror", (e) => problems.push(String(e)));
  page.on("response", (r) => { if (r.status() >= 500) problems.push(`${r.status()} ${r.url()}`); });
});
test.afterAll(() => page.close());

test("the first visitor creates the owner account", async () => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Create the first account" })).toBeVisible();
  await page.getByLabel("Your name").fill("Owner");
  await page.getByLabel("Organization name").fill("Example Team");
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("Password").fill("short");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Create the first account" })).toBeVisible();
  await inspect("01-register");
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Nothing needs you right now" })).toBeVisible();
  await inspect("02-overview-empty");
});

test("a repository is connected, read-only at first", async () => {
  await menu("Settings").click();
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Connect" }).click();
  await page.getByRole("button", { name: "Add repository" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Add", exact: true }).click();
  await expect(page.getByRole("dialog").getByText("Added")).toBeVisible();
  await page.getByRole("button", { name: "Close" }).click();
  await inspect("03-settings");
});

test("a project and a workspace are created", async () => {
  await menu("Projects").click();
  await page.getByRole("button", { name: "New project" }).click();
  const form = page.getByRole("dialog");
  await form.getByLabel("Name").fill("Hello Wanger");
  await form.getByLabel("Description").fill("Small Python library used to try the workflow");
  await expect(form.getByLabel("Repository")).toContainText("demo/hello-wanger");
  await form.getByLabel("Repository").selectOption({ label: "demo/hello-wanger" });
  await form.getByLabel("Test command").fill("python3 -m unittest discover");
  await form.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByRole("heading", { name: "Hello Wanger" })).toBeVisible();
  await expect(page.getByText("Initial commit").first()).toBeVisible();

  await page.getByRole("button", { name: "New workspace" }).click();
  await form.getByLabel("Name").fill("main-copy");
  await form.getByLabel("Template").selectOption("python");
  await form.getByLabel("Where it runs").selectOption(process.env.E2E_RUNTIME ?? "local");
  await form.getByRole("button", { name: "Create workspace" }).click();
  await expect(page.getByRole("heading", { name: "main-copy" })).toBeVisible();
  await expect(page.getByText("Ready", { exact: true }).first()).toBeVisible();
});

test("a command runs in the workspace and its output is shown", async () => {
  await page.getByLabel("Command", { exact: true }).fill("ls && echo done-$((40+2))");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText("done-42")).toBeVisible();
  await expect(page.getByText("Succeeded").first()).toBeVisible();
  await inspect("04-workspace");
});

test("mock agents are added", async () => {
  await menu("Agents").click();
  await page.getByRole("button", { name: "Add a mock team" }).click();
  await expect(page.getByRole("heading", { level: 2 })).toHaveCount(6);
  await inspect("05-agents");
});

test("a task runs, survives a used-up quota and stops for a person", async () => {
  await menu("Tasks").click();
  await page.getByRole("button", { name: "New task" }).click();
  const form = page.getByRole("dialog");
  await form.getByLabel("What should change?").fill(TASK);
  await expect(form.getByLabel("Workspace")).toContainText("main-copy");
  await inspect("06-new-task");
  await form.getByRole("button", { name: "Create task" }).click();
  await expect(page.getByRole("heading", { name: TASK })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Your decision" })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("demo-developer-limited handed over to demo-developer: Quota exhausted")).toBeVisible();
  await expect(page.getByRole("region", { name: "Change" })).toContainText("def farewell");
  await inspect("07-run-approval");
});

test("the test result comes from a real test run", async () => {
  await page.getByRole("button", { name: /^Testing/ }).click();
  await expect(page.getByText("Exit code 0", { exact: true }).first()).toBeVisible();
  await expect(page.getByText(/Ran \d+ tests? in/)).toBeVisible();
});

test("approval does not publish; publishing needs write access and a confirmation", async () => {
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByRole("button", { name: "Create pull request" }).click();
  const form = page.getByRole("dialog");
  await form.getByRole("button", { name: "Create pull request" }).click();
  await expect(form).toBeVisible(); // The confirmation is required.
  await form.getByLabel(/Push this branch/).check();
  await form.getByRole("button", { name: "Create pull request" }).click();
  await expect(form.getByRole("alert")).toBeVisible();
  await form.getByRole("button", { name: "Close" }).click();

  const run = page.url();
  await menu("Settings").click();
  await page.getByLabel(/Allow pushing new branches/).click();
  await expect(page.getByLabel(/Allow pushing new branches/)).toBeChecked();
  await page.goto(run);
  await page.getByRole("button", { name: "Create pull request" }).click();
  await form.getByLabel(/Push this branch/).check();
  await form.getByRole("button", { name: "Create pull request" }).click();
  await expect(page.getByText(/Pull request #1 is open/)).toBeVisible();
  await inspect("08-run-published");
});

test("the project shows the pull request and the run history", async () => {
  await page.getByRole("link", { name: "Project", exact: true }).click();
  await expect(page.getByText(`#1 ${TASK}`)).toBeVisible();
  await expect(page.getByText("History (1)")).toBeVisible();
  await inspect("09-project");
  for (const [name, file] of [["Overview", "10-overview"], ["Tasks", "11-tasks"], ["Workspaces", "12-workspaces"], ["Executions", "13-executions"], ["Usage", "14-usage"]] as const) {
    await menu(name).click();
    await page.waitForLoadState("networkidle");
    await expect(page.getByRole("status", { name: "Loading" })).toHaveCount(0);
    await inspect(file);
  }
});

test("Persian mirrors the layout and is remembered after a reload", async () => {
  await menu("Overview").click();
  await page.getByRole("button", { name: "فارسی" }).click();
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await page.reload();
  await expect(page.getByRole("heading", { name: "وظیفه‌ها" }).or(page.getByRole("link", { name: "وظیفه‌ها" })).first()).toBeVisible();
  const side = await page.getByRole("navigation").boundingBox();
  expect(side!.x).toBeGreaterThan(640);
  for (const [path, file] of [["/", "20-fa-overview"], ["/agents", "21-fa-agents"], ["/settings", "22-fa-settings"], ["/usage", "23-fa-usage"]] as const) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    await inspect(file);
  }
  await page.goto("/");
  await page.getByRole("link", { name: TASK }).first().click();
  await expect(page.getByText(/درخواست ادغام شمارهٔ/)).toBeVisible();
  await inspect("24-fa-run");
});

test("every page fits a phone, in both languages and in dark mode", async () => {
  await page.setViewportSize({ width: 390, height: 844 });
  const run = new URL(page.url()).pathname;
  for (const [path, file] of [["/", "30-phone-fa"], [run, "31-phone-fa-run"]] as const) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    await inspect(file);
  }
  await page.getByRole("button", { name: "فهرست" }).click();
  await page.getByRole("button", { name: "English" }).click();
  await page.emulateMedia({ colorScheme: "dark" });
  for (const [path, file] of [["/", "32-phone-dark"], [run, "33-phone-dark-run"], ["/projects", "34"], ["/tasks", "35"], ["/workspaces", "36"], ["/agents", "37"], ["/executions", "38"], ["/usage", "39"], ["/settings", "40"]] as const) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    await inspect(file);
  }
  await page.setViewportSize({ width: 1280, height: 860 });
  for (const [path, file] of [["/", "41-dark"], [run, "42-dark-run"], ["/usage", "43-dark-usage"]] as const) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    await inspect(file);
  }
});

test("signing out ends the session", async () => {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await page.goto("/settings");
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("Password").fill("the wrong password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await inspect("50-sign-in-error");
});

test("no screen had an accessibility finding, sideways scrolling, a script error or a server error", () => {
  expect(findings).toEqual([]);
  expect(problems).toEqual([]);
});
