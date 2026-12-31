import type { Run, Step } from "./api";
import { useI18n } from "./i18n";
import { Status } from "./ui";

const DOT: Record<string, string> = {
  SUCCEEDED: "bg-ok border-ok", RUNNING: "border-brand bg-brand", READY: "border-brand bg-ground", FAILED: "bg-bad border-bad rounded-none",
  WAITING_FOR_AGENT: "bg-warn border-warn rotate-45 rounded-none", WAITING_FOR_APPROVAL: "bg-warn border-warn rotate-45 rounded-none",
};

/** Steps that share the same dependencies run side by side, so they share a stop on the track. */
export function stages(steps: Step[]): Step[][] {
  const depth = new Map<string, number>();
  for (const step of steps) depth.set(step.key, 1 + Math.max(-1, ...step.depends_on.map((d) => depth.get(d) ?? 0)));
  const out: Step[][] = [];
  for (const step of steps) (out[depth.get(step.key)!] ??= []).push(step);
  return out;
}

/** The small version used in lists: one mark per step. */
export function MiniTrack({ run }: { run: Run }) {
  const { t, label } = useI18n();
  const done = run.steps.filter((s) => s.status === "SUCCEEDED").length;
  return (
    <span role="img" aria-label={t("{done} of {total} steps finished", { done, total: run.steps.length })} className="inline-flex items-center">
      {run.steps.map((step, i) => (
        <span key={step.id} className="inline-flex items-center" title={`${label(step.key)}: ${label(step.status)}`}>
          {i > 0 && <span className={`h-0.5 w-3 ${step.status === "PENDING" ? "bg-line" : "bg-ok"}`} />}
          <span className={`size-2.5 rounded-full border-2 ${DOT[step.status] ?? "border-line bg-ground"}`} />
        </span>
      ))}
    </span>
  );
}

/** The product's central picture: where a task is, who holds it, and where it changed hands. */
export function Track({ run, selected, onSelect }: { run: Run; selected?: string; onSelect: (id: string) => void }) {
  const { t, label } = useI18n();
  const columns = stages(run.steps);
  return (
    <div className="overflow-x-auto rounded-xl border border-line bg-raised p-5" tabIndex={0} role="region" aria-label={t("Workflow")}>
      <ol className="flex min-w-max gap-0 md:min-w-0">
        {columns.map((group, index) => {
          const reached = group.some((s) => s.status !== "PENDING" && s.status !== "CANCELLED");
          const live = group.some((s) => s.status === "RUNNING");
          return (
            <li key={index} className="relative flex w-44 flex-none flex-col gap-2 pt-7 md:w-auto md:flex-1">
              <span aria-hidden className={`absolute top-2 h-1 ${index === 0 ? "start-2" : "start-0"} ${index === columns.length - 1 ? "w-2" : "end-0"} ${live ? "track-live" : reached ? "bg-ok" : "bg-line"}`} />
              <span aria-hidden className={`absolute start-0 top-0.5 size-4 rounded-full border-[3px] ${DOT[group.find((s) => s.status !== "SUCCEEDED")?.status ?? "SUCCEEDED"] ?? "border-line bg-ground"}`} />
              {group.map((step) => (
                <button key={step.id} type="button" onClick={() => onSelect(step.id)} aria-pressed={selected === step.id}
                  className={`me-3 rounded-lg border p-3 text-start ${selected === step.id ? "border-brand bg-ground" : "border-transparent hover:bg-ground"}`}>
                  <span className="block font-semibold">{label(step.key)}</span>
                  <Status value={step.status} />
                  {(step.data.handoffs ?? []).map((h, i) => (
                    <span key={i} className="mt-1.5 block text-[13px]">
                      <s className="text-muted">{h.from}</s>
                      <span className="block text-warn">{label(h.reason)}</span>
                    </span>
                  ))}
                  {step.agent_name && <span className="mt-0.5 block text-[13px] text-muted">{step.agent_name}</span>}
                </button>
              ))}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
