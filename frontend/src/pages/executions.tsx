import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";
import { api, isMoving, shellLine, useGet, useSend, type Execution, type Log } from "../api";
import { useI18n } from "../i18n";
import { useSession } from "../session";
import { Button, Empty, Facts, Load, PageHead, Problem, SelectField, Status } from "../ui";
import { ExecutionTable } from "./overview";

export function ExecutionsPage() {
  const { t, label } = useI18n();
  const [status, setStatus] = useState("");
  const executions = useGet<Execution[]>(`/executions?limit=100${status ? `&status=${status}` : ""}`, 4000);
  return (
    <>
      <PageHead title={t("Executions")} />
      <div className="mb-5 max-w-56">
        <SelectField label={t("Status")} name="status" value={status} onChange={setStatus} options={[{ value: "", text: t("Any status") }, ...["RUNNING", "SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELLED", "UNKNOWN"].map((s) => ({ value: s, text: label(s) }))]} />
      </div>
      <Load query={executions} empty={<Empty title={t("Nothing here")}>{t("Commands and agent calls appear here as they happen.")}</Empty>}>{(rows) => <ExecutionTable rows={rows} />}</Load>
    </>
  );
}

/** Fetches only lines it does not have yet. */
function useLogs(execution: Execution) {
  const [lines, setLines] = useState<Log[]>([]);
  const live = isMoving(execution.status);
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    let last = 0;
    setLines([]);
    const poll = async () => {
      try {
        const rows = await api<Log[]>(`/executions/${execution.id}/logs?after=${last}`);
        if (stopped) return;
        if (rows.length) {
          last = rows[rows.length - 1]!.id;
          setLines((old) => [...old, ...rows]);
        }
        if (rows.length === 2000) return void poll();
      } catch {
        // The next poll tries again; the execution status is loaded separately and shows real problems.
      }
      if (!stopped && live) timer = setTimeout(poll, 1000);
    };
    void poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, [execution.id, live]);
  return lines;
}

export function LogView({ execution }: { execution: Execution }) {
  const { t, time } = useI18n();
  const { can } = useSession();
  const lines = useLogs(execution);
  const cancel = useSend(`/executions/${execution.id}/cancel`);
  const running = execution.status === "RUNNING" || execution.status === "QUEUED";
  return (
    <div className="overflow-hidden rounded-lg border border-line">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line bg-raised px-4 py-2">
        <bdi dir="ltr" className="code min-w-0 break-all">{execution.argv.length ? shellLine(execution.argv) : execution.label}</bdi>
        <span className="flex items-center gap-4 text-sm">
          {execution.exit_code !== null && <span className="text-muted">{t("Exit code {code}", { code: String(execution.exit_code) })}</span>}
          <Status value={execution.status} />
          {running && execution.kind === "command" && !execution.run_id && can("workspace.exec") && <Button kind="quiet" busy={cancel.isPending} onClick={() => cancel.mutate({})}>{t("Cancel")}</Button>}
        </span>
      </div>
      <div dir="ltr" role="log" aria-label={t("Output")} tabIndex={0} className="max-h-[480px] min-h-24 overflow-auto p-4 font-mono text-[13px] leading-relaxed">
        {lines.map((l) => (
          <div key={l.id} className="flex gap-4">
            <time className="flex-none text-muted select-none">{time(l.created_at)}</time>
            <span className={`break-all whitespace-pre-wrap ${l.stream === "stderr" ? "text-warn" : l.stream === "system" ? "text-bad" : ""}`}>{l.message}</span>
          </div>
        ))}
        {!lines.length && <span className="font-sans text-muted">{running ? t("Waiting for output") : t("No output")}</span>}
      </div>
      {execution.error_message && <p className="border-t border-line px-4 py-2 text-sm text-bad" dir="auto">{execution.error_message}</p>}
      <Problem error={cancel.error} />
    </div>
  );
}

export function ExecutionPage() {
  const { id } = useParams();
  const i18n = useI18n();
  const { t } = i18n;
  const query = useGet<Execution>(`/executions/${id}`, (d) => (isMoving(d?.status) ? 1000 : 0) || 30_000);
  return (
    <Load query={query}>
      {(e) => (
        <>
          <PageHead back={{ to: "/executions", text: t("Executions") }} title={<bdi>{e.argv.length ? shellLine(e.argv) : e.label}</bdi>}
            meta={<><Status value={e.status} />{e.run_id && <Link to={`/runs/${e.run_id}`} className="text-brand hover:underline">{t("Open the run")}</Link>}{e.workspace_id && <Link to={`/workspaces/${e.workspace_id}`} className="text-brand hover:underline">{t("Open the workspace")}</Link>}</>} />
          <div className="mb-8">
            <Facts items={[
              [t("Started"), e.started_at ? i18n.dateTime(e.started_at) : "–"],
              [t("Duration"), e.duration_ms === null ? "–" : i18n.duration(e.duration_ms)],
              ...(e.kind === "command"
                ? ([[t("CPU time"), e.cpu_seconds === null ? t("Not measured") : i18n.duration(e.cpu_seconds * 1000)], [t("Peak memory"), e.peak_memory_bytes === null ? t("Not measured") : i18n.bytes(e.peak_memory_bytes)]] as [string, string][])
                : ([[t("Tokens in / out"), `${e.input_tokens === null ? "–" : i18n.number(e.input_tokens)} / ${e.output_tokens === null ? "–" : i18n.number(e.output_tokens)}`], [t("Estimated cost"), e.estimated_cost_usd === null ? t("Unknown") : i18n.money(e.estimated_cost_usd)]] as [string, string][])),
              ...(e.error_category ? ([[t("Reason"), i18n.label(e.error_category)]] as [string, string][]) : []),
            ]} />
          </div>
          {e.kind === "command" ? <LogView execution={e} /> : (
            <div className="grid gap-3">
              {e.error_message && <p className="rounded-md border border-bad px-3 py-2 text-sm text-bad">{e.error_message}</p>}
              {e.output && <pre dir="ltr" className="code overflow-x-auto rounded-lg border border-line bg-raised p-4 whitespace-pre-wrap">{JSON.stringify(e.output, null, 2)}</pre>}
            </div>
          )}
        </>
      )}
    </Load>
  );
}
