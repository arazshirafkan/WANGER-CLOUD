import { useState } from "react";
import { useGet, type Usage } from "../api";
import { useI18n } from "../i18n";
import { Empty, Facts, Load, PageHead, Section, SelectField, Table } from "../ui";

export function UsagePage() {
  const i18n = useI18n();
  const { t, number } = i18n;
  const [days, setDays] = useState("30");
  const usage = useGet<Usage>(`/usage?days=${days}`);
  return (
    <>
      <PageHead title={t("Usage")} />
      <div className="mb-6 max-w-48"><SelectField label={t("Period")} name="days" value={days} onChange={setDays} options={["7", "30", "90"].map((d) => ({ value: d, text: t("Last {n} days", { n: Number(d) }) }))} /></div>
      <Load query={usage}>
        {(u) => (
          <>
            <div className="mb-10">
              <Facts items={[
                [t("Executions"), number(u.totals.executions)], [t("Failed"), number(u.totals.failed)],
                [t("CPU time"), i18n.duration(u.totals.cpu_seconds * 1000)],
                [t("Peak memory"), u.totals.peak_memory_bytes === null ? t("Not measured") : i18n.bytes(u.totals.peak_memory_bytes)],
                [t("Tokens in / out"), `${number(u.totals.input_tokens)} / ${number(u.totals.output_tokens)}`],
                [t("Estimated cost"), <>{i18n.money(u.totals.estimated_cost_usd)}{u.totals.unpriced_executions > 0 && <span className="block text-[13px] text-warn">{t("{n} calls of unknown cost", { n: u.totals.unpriced_executions })}</span>}</>],
              ]} />
            </div>
            {u.totals.executions === 0 ? <Empty title={t("Nothing was executed in this period")} /> : (
              <>
                <Section title={t("Executions per day")}><DailyChart rows={u.daily} days={Number(days)} /></Section>
                <div className="grid gap-x-10 lg:grid-cols-2">
                  <Section title={t("By agent")}>
                    <Table label={t("By agent")} head={[t("Agent"), t("Calls"), t("Failed"), t("Quota failures"), t("Average time")]}>
                      {u.by_agent.map((a) => <tr key={a.agent}><td className="font-medium">{a.agent}</td><td>{number(a.executions)}</td><td>{number(a.failed)}</td><td>{number(a.quota_failures)}</td><td className="whitespace-nowrap">{i18n.duration(a.average_ms)}</td></tr>)}
                    </Table>
                  </Section>
                  <Section title={t("By project")}>
                    <Table label={t("By project")} head={[t("Project"), t("Executions"), t("CPU time")]}>
                      {u.by_project.map((p) => <tr key={p.project}><td className="font-medium">{p.project}</td><td>{number(p.executions)}</td><td>{i18n.duration(p.cpu_seconds * 1000)}</td></tr>)}
                    </Table>
                  </Section>
                </div>
              </>
            )}
          </>
        )}
      </Load>
    </>
  );
}

/** Stacked columns per day. Time runs left to right in both languages, as in Persian financial charts. */
function DailyChart({ rows, days }: { rows: Usage["daily"]; days: number }) {
  const { t, number, day } = useI18n();
  const [hover, setHover] = useState<number | null>(null);
  const today = Date.now();
  const byDate = new Map(rows.map((r) => [r.date, r]));
  const data = Array.from({ length: days }, (_, i) => {
    const date = new Date(today - (days - 1 - i) * 86_400_000).toISOString().slice(0, 10);
    return byDate.get(date) ?? { date, agent: 0, command: 0 };
  });
  const max = Math.max(1, ...data.map((d) => d.agent + d.command));
  const shown = hover === null ? null : data[hover]!;
  return (
    <figure>
      <figcaption className="mb-3 flex min-h-6 flex-wrap gap-x-5 text-sm">
        <span className="flex items-center gap-2"><i className="size-3 rounded-sm bg-series-agent" />{t("Agent calls")}{shown && <b>{number(shown.agent)}</b>}</span>
        <span className="flex items-center gap-2"><i className="size-3 rounded-sm bg-series-command" />{t("Commands")}{shown && <b>{number(shown.command)}</b>}</span>
        <span className="text-muted">{shown ? day(shown.date) : t("Most in a day: {n}", { n: max })}</span>
      </figcaption>
      <div dir="ltr" className="flex h-44 items-end border-b border-line" onMouseLeave={() => setHover(null)}>
        {data.map((d, i) => (
          <div key={d.date} onMouseEnter={() => setHover(i)} className={`flex h-full flex-1 flex-col justify-end gap-0.5 px-px ${hover === i ? "bg-raised" : ""}`}>
            {d.command > 0 && <div className="mx-auto w-full max-w-6 rounded-t bg-series-command" style={{ height: `${(d.command / max) * 96}%` }} />}
            {d.agent > 0 && <div className={`mx-auto w-full max-w-6 bg-series-agent ${d.command ? "" : "rounded-t"}`} style={{ height: `${(d.agent / max) * 96}%` }} />}
          </div>
        ))}
      </div>
      <div dir="ltr" className="mt-1.5 flex justify-between text-[13px] text-muted"><span>{day(data[0]!.date)}</span><span>{day(data[data.length - 1]!.date)}</span></div>
      <details className="mt-3 text-sm"><summary className="text-brand">{t("Show as a table")}</summary>
        <Table label={t("Executions per day")} head={[t("Date"), t("Agent calls"), t("Commands")]}>{data.filter((d) => d.agent + d.command).map((d) => <tr key={d.date}><td>{day(d.date)}</td><td>{number(d.agent)}</td><td>{number(d.command)}</td></tr>)}</Table>
      </details>
    </figure>
  );
}
