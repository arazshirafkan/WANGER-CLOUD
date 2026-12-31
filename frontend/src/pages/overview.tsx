import { Link } from "react-router";
import { isMoving, shellLine, useGet, type Agent, type Approval, type Connection, type Execution, type Project, type Provider, type Resources, type Run, type Usage, type Workspace } from "../api";
import { MiniTrack } from "../flow";
import { useI18n } from "../i18n";
import { useSession } from "../session";
import { Load, PageHead, Section, Status, Table } from "../ui";

export function OverviewPage() {
  const i18n = useI18n();
  const { t, number } = i18n;
  const { can } = useSession();
  const projects = useGet<Project[]>("/projects");
  const agents = useGet<Agent[]>("/agents", 15_000);
  const workspaces = useGet<Workspace[]>("/workspaces", 10_000);
  const connections = useGet<Connection[]>("/repositories/connections");
  const approvals = useGet<Approval[]>("/approvals?status=PENDING", 5000);
  const runs = useGet<Run[]>("/orchestration/runs", (d) => (d?.some((r) => isMoving(r.status)) ? 2000 : 10_000));
  const executions = useGet<Execution[]>("/executions?limit=6", 5000);
  const resources = useGet<Resources>("/resources", 10_000);
  const usage = useGet<Usage>("/usage?days=30", 30_000);

  const waiting = runs.data?.filter((r) => r.status === "WAITING_FOR_AGENT") ?? [];
  const running = runs.data?.filter((r) => isMoving(r.status)) ?? [];
  const ready = agents.data?.filter((a) => a.enabled && a.health_status !== "UNHEALTHY" && a.quota_status !== "EXHAUSTED") ?? [];
  const attention = (approvals.data?.length ?? 0) + waiting.length;
  const headline = !approvals.data || !runs.data
    ? t("Overview")
    : attention
    ? t("{n} waiting for you", { n: attention })
    : running.length
      ? t("{n} running, nothing needs you", { n: running.length })
      : t("Nothing needs you right now");

  const steps: [boolean, string, string][] = [
    [!!connections.data?.some((c) => c.status === "connected"), t("Connect GitHub or the demo repository"), "/settings"],
    [!!projects.data?.length, t("Create a project"), "/projects"],
    [!!agents.data?.length, t("Add agents"), "/agents"],
    [!!workspaces.data?.length, t("Create a workspace"), "/workspaces"],
    [!!runs.data?.length, t("Start a task"), "/tasks"],
  ];
  const loaded = projects.data && agents.data && workspaces.data && connections.data && runs.data;
  const next = steps.findIndex(([done]) => !done);

  return (
    <>
      <PageHead title={headline} />
      {loaded && next >= 0 && can("task.write") && (
        <Section title={t("Set up")}>
          <ol className="grid gap-px overflow-hidden rounded-xl border border-line bg-line sm:grid-cols-5">
            {steps.map(([done, text, to], i) => (
              <li key={to} className={`p-4 ${i === next ? "bg-brand-fill text-white" : "bg-ground"}`}>
                {i === next ? <Link to={to} className="font-semibold underline">{text}</Link> : <span className={done ? "text-muted" : ""}>{text}</span>}
                {done && <span className="block text-sm text-ok">{t("Done")}</span>}
              </li>
            ))}
          </ol>
        </Section>
      )}

      {attention > 0 && (
        <Section title={t("Waiting for you")}>
          <ul className="divide-y divide-line rounded-xl border border-line bg-raised">
            {approvals.data?.map((a) => (
              <li key={a.id}><Link to={`/runs/${a.run_id}`} className="flex flex-wrap items-center justify-between gap-2 px-5 py-4 hover:bg-ground">
                <span className="font-semibold">{a.title}</span><span className="text-sm text-warn">{t("Needs a decision")}</span>
              </Link></li>
            ))}
            {waiting.map((r) => (
              <li key={r.id}><Link to={`/runs/${r.id}`} className="flex flex-wrap items-center justify-between gap-2 px-5 py-4 hover:bg-ground">
                <span className="font-semibold">{r.task_title}</span><Status value={r.status} />
              </Link></li>
            ))}
          </ul>
        </Section>
      )}

      <Section title={t("Recent runs")} aside={<Link to="/tasks" className="text-sm text-brand hover:underline">{t("All tasks")}</Link>}>
        <Load query={runs} empty={<p className="text-muted">{t("No task has run yet.")}</p>}>
          {(rows) => (
            <Table label={t("Recent runs")} head={[t("Task"), t("Progress"), t("Status"), t("Started")]}>
              {rows.slice(0, 6).map((r) => (
                <tr key={r.id}>
                  <td className="min-w-48"><Link to={`/runs/${r.id}`} className="font-medium text-brand hover:underline">{r.task_title}</Link></td>
                  <td><MiniTrack run={r} /></td>
                  <td><Status value={r.status} /></td>
                  <td className="whitespace-nowrap text-muted">{i18n.ago(r.created_at)}</td>
                </tr>
              ))}
            </Table>
          )}
        </Load>
      </Section>

      <div className="grid gap-x-10 lg:grid-cols-2">
        <Section title={t("Agents")} aside={agents.data && <span className="text-sm text-muted">{t("{ready} of {total} available", { ready: ready.length, total: agents.data.length })}</span>}>
          <Load query={agents} empty={<p className="text-muted">{t("No agents yet.")}</p>}>
            {(rows) => (
              <ul className="divide-y divide-line border-y border-line">
                {rows.slice(0, 7).map((a) => (
                  <li key={a.id} className="flex items-center justify-between gap-3 py-2.5 text-sm">
                    <span className="min-w-0 truncate font-medium">{a.name}</span>
                    {a.quota_status === "EXHAUSTED" ? <span className="text-warn">{t("Quota used up")}</span> : a.enabled ? <Status value={a.health_status} /> : <span className="text-muted">{t("Disabled")}</span>}
                  </li>
                ))}
              </ul>
            )}
          </Load>
        </Section>
        <Section title={t("System")}>
          <SystemHealth />
          {resources.data && (
            <dl className="mt-4 grid gap-3 text-sm">
              <Meter label={t("Workspaces")} {...resources.data.workspaces} />
              <Meter label={t("Running executions")} {...resources.data.executions} />
              <Line label={t("Workspace storage")} value={i18n.bytes(resources.data.disk_bytes)} />
              {usage.data && <Line label={t("Agent cost, last 30 days")} value={`${i18n.money(usage.data.totals.estimated_cost_usd)}${usage.data.totals.unpriced_executions ? ` + ${t("{n} calls of unknown cost", { n: usage.data.totals.unpriced_executions })}` : ""}`} />}
              <Line label={t("Repository connections")} value={connections.data ? number(connections.data.filter((c) => c.status === "connected").length) : "–"} />
            </dl>
          )}
        </Section>
      </div>

      <Section title={t("Recent executions")} aside={<Link to="/executions" className="text-sm text-brand hover:underline">{t("All executions")}</Link>}>
        <Load query={executions} empty={<p className="text-muted">{t("Nothing has been executed yet.")}</p>}>
          {(rows) => <ExecutionTable rows={rows} />}
        </Load>
      </Section>
    </>
  );
}

function SystemHealth() {
  const providers = useGet<Provider[]>("/providers");
  return (
    <ul className="divide-y divide-line border-y border-line text-sm">
      {providers.data?.filter((p) => p.status === "available").map((p) => <RuntimeHealth key={p.id} provider={p} />)}
    </ul>
  );
}
function RuntimeHealth({ provider }: { provider: Provider }) {
  const health = useGet<{ healthy: boolean; message: string }>(`/providers/${provider.id}/health`, 30_000);
  return (
    <li className="flex items-center justify-between gap-3 py-2.5">
      <span className="font-medium">{provider.name}</span>
      {health.data && <span title={health.data.message}><Status value={health.data.healthy ? "HEALTHY" : "UNHEALTHY"} /></span>}
    </li>
  );
}
const Line = ({ label, value, share }: { label: string; value: string; share?: number }) => (
  <div className="flex flex-wrap justify-between gap-x-4">
    <dt className="text-muted">{label}</dt>
    <dd className={`text-end font-medium ${share === undefined ? "" : "contents"}`}>
      {value}
      {share !== undefined && <span aria-hidden className="mt-1.5 block h-1.5 w-full overflow-hidden rounded-full bg-line"><span className={`block h-full rounded-full ${share >= 1 ? "bg-warn" : "bg-brand"}`} style={{ width: `${Math.min(1, share) * 100}%` }} /></span>}
    </dd>
  </div>
);
function Meter({ label, used, limit }: { label: string; used: number; limit: number }) {
  const { t } = useI18n();
  return <Line label={label} value={t("{used} of {limit}", { used, limit })} share={used / limit} />;
}

export function ExecutionTable({ rows }: { rows: Execution[] }) {
  const i18n = useI18n();
  const { t } = i18n;
  return (
    <Table label={t("Executions")} head={[t("What"), t("Kind"), t("Status"), t("Duration"), t("When")]}>
      {rows.map((e) => (
        <tr key={e.id}>
          <td className="max-w-96 min-w-48"><Link to={`/executions/${e.id}`} className="break-words text-brand hover:underline"><bdi className={e.kind === "command" ? "code" : "font-medium"}>{e.argv.length ? shellLine(e.argv) : e.label}</bdi></Link></td>
          <td>{i18n.label(e.kind)}</td>
          <td><Status value={e.status} />{e.error_category && <span className="block text-[13px] text-muted">{i18n.label(e.error_category)}</span>}</td>
          <td className="whitespace-nowrap">{e.duration_ms === null ? "–" : i18n.duration(e.duration_ms)}</td>
          <td className="whitespace-nowrap text-muted">{i18n.ago(e.created_at)}</td>
        </tr>
      ))}
    </Table>
  );
}
