import { defineConfig } from "@playwright/test";

const api = "http://localhost:8100";
// Set this to test a running deployment with an empty database, for example the Compose stack.
const deployed = process.env.E2E_BASE_URL;

export default defineConfig({
  testDir: "e2e",
  // The tests tell one story on one database, so they run in order.
  workers: 1,
  fullyParallel: false,
  timeout: 90_000,
  expect: { timeout: 20_000 },
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { baseURL: deployed ?? "http://localhost:4173", viewport: { width: 1280, height: 860 }, screenshot: "only-on-failure" },
  webServer: deployed ? undefined : [
    { command: "./e2e/stack.sh", url: `${api}/readyz`, timeout: 60_000, stdout: "pipe", gracefulShutdown: { signal: "SIGTERM", timeout: 10_000 } },
    { command: "npx vite build && npx vite preview --port 4173 --strictPort", url: "http://localhost:4173", timeout: 60_000, env: { WANGER_API_URL: api } },
  ],
});
