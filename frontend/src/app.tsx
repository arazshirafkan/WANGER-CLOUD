import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { BrowserRouter, Link, NavLink, Navigate, Route, Routes, useLocation } from "react-router";
import { api, useGet, useSend, type ApiError, type Approval } from "./api";
import type { Text } from "./fa";
import { hasLocalChoice, I18nProvider, useI18n } from "./i18n";
import { AgentsPage } from "./pages/agents";
import { AuthPage } from "./pages/auth";
import { ExecutionPage, ExecutionsPage } from "./pages/executions";
import { OverviewPage } from "./pages/overview";
import { ProjectPage, ProjectsPage } from "./pages/projects";
import { RunPage } from "./pages/run";
import { SettingsPage } from "./pages/settings";
import { TasksPage } from "./pages/tasks";
import { UsagePage } from "./pages/usage";
import { WorkspacePage, WorkspacesPage } from "./pages/workspaces";
import { SessionProvider, useMe, useSession } from "./session";
import { Empty, Load } from "./ui";

export const makeClient = () =>
  new QueryClient({
    defaultOptions: {
      queries: { retry: (count, error) => ((error as ApiError).status ?? 0) === 0 && count < 2, staleTime: 1000 },
    },
  });
const client = makeClient();

export function App() {
  return (
    <QueryClientProvider client={client}>
      <I18nProvider>
        <BrowserRouter><Root /></BrowserRouter>
      </I18nProvider>
    </QueryClientProvider>
  );
}

export function Root() {
  const me = useMe();
  const { setLocale } = useI18n();
  const saved = me.data?.user.locale;
  useEffect(() => {
    if (saved && !hasLocalChoice()) setLocale(saved);
  }, [saved, setLocale]);
  if (me.error?.status === 401) return <AuthPage />;
  return (
    <div className="h-full">
      <Load query={me}>{(data) => <SessionProvider me={data}><Shell /></SessionProvider>}</Load>
    </div>
  );
}

const NAV: [string, Text][] = [
  ["/", "Overview"], ["/projects", "Projects"], ["/tasks", "Tasks"], ["/workspaces", "Workspaces"], ["/agents", "Agents"],
  ["/executions", "Executions"], ["/usage", "Usage"], ["/settings", "Settings"],
];

function Shell() {
  const { t, locale, setLocale, number } = useI18n();
  const { me, organizationId, switchTo } = useSession();
  const [open, setOpen] = useState(false);
  const location = useLocation();
  const queries = useQueryClient();
  const approvals = useGet<Approval[]>("/approvals?status=PENDING", 10_000);
  const logout = useSend("/auth/logout");
  useEffect(() => setOpen(false), [location.pathname]);

  const changeLocale = () => {
    const next = locale === "en" ? "fa" : "en";
    setLocale(next);
    void api("/auth/me", { method: "PATCH", body: { locale: next } });
  };
  return (
    <div className="flex min-h-full flex-col lg:flex-row">
      <a href="#content" className="sr-only focus:not-sr-only focus:absolute focus:z-10 focus:bg-ground focus:p-3">{t("Skip to content")}</a>
      <div className="flex-none bg-side text-white lg:sticky lg:top-0 lg:flex lg:h-dvh lg:w-56 lg:flex-col lg:overflow-y-auto">
        <div className="flex items-center justify-between px-5 py-4">
          <Link to="/" className="flex items-center gap-2.5 text-[17px] font-semibold"><img src="/icon.svg" alt="" className="size-7 rounded-md ring-1 ring-white/25" />Wanger Cloud</Link>
          <button type="button" aria-expanded={open} aria-controls="menu" onClick={() => setOpen(!open)} className="min-h-11 px-2 text-sm font-semibold lg:hidden">{t("Menu")}</button>
        </div>
        <div id="menu" className={`${open ? "flex" : "hidden"} flex-1 flex-col px-3 pb-4 lg:flex`}>
          <nav aria-label={t("Main")}>
            {NAV.map(([to, text]) => (
              <NavLink key={to} to={to} end={to === "/"} className={({ isActive }) => `flex min-h-10 items-center justify-between rounded-md px-3 text-[15px] ${isActive ? "bg-white font-semibold text-[#1d3fae]" : "text-white hover:bg-white/12"}`}>
                {t(text)}
                {to === "/" && !!approvals.data?.length && (
                  <span className="rounded-full bg-[#ffd9a8] px-2 text-xs font-semibold text-[#4a2a00]" title={t("Waiting for your review")}>{number(approvals.data.length)}</span>
                )}
              </NavLink>
            ))}
          </nav>
          <div className="mt-6 grid gap-1 border-t border-white/25 px-3 pt-4 text-sm lg:mt-auto">
            {me.memberships.length > 1 && (
              <select aria-label={t("Organization")} value={organizationId} onChange={(e) => { queries.clear(); switchTo(e.target.value); }} className="mb-2 rounded-md bg-white/12 px-2 py-2 [&>option]:text-black">
                {me.memberships.map((m) => <option key={m.organization_id} value={m.organization_id}>{m.organization_name}</option>)}
              </select>
            )}
            <span className="truncate font-medium">{me.user.display_name}</span>
            <button type="button" onClick={changeLocale} lang={locale === "en" ? "fa" : "en"} className="min-h-9 text-start hover:underline">{locale === "en" ? "فارسی" : "English"}</button>
            <button type="button" onClick={() => logout.mutate({}, { onSuccess: () => queries.clear() })} className="min-h-9 text-start hover:underline">{t("Sign out")}</button>
          </div>
        </div>
      </div>
      <main id="content" className="mx-auto w-full max-w-[1240px] min-w-0 flex-1 px-4 py-8 sm:px-8">
        <Routes>
          <Route path="/" element={<OverviewPage />} />
          <Route path="/projects" element={<ProjectsPage />} />
          <Route path="/projects/:id" element={<ProjectPage />} />
          <Route path="/tasks" element={<TasksPage />} />
          <Route path="/runs/:id" element={<RunPage />} />
          <Route path="/workspaces" element={<WorkspacesPage />} />
          <Route path="/workspaces/:id" element={<WorkspacePage />} />
          <Route path="/agents" element={<AgentsPage />} />
          <Route path="/executions" element={<ExecutionsPage />} />
          <Route path="/executions/:id" element={<ExecutionPage />} />
          <Route path="/usage" element={<UsagePage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/join" element={<Navigate to="/" replace />} />
          <Route path="*" element={<Empty title={t("This page does not exist")}><Link to="/" className="text-brand underline">{t("Go to the overview")}</Link></Empty>} />
        </Routes>
      </main>
    </div>
  );
}
