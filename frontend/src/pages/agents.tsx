import { useState } from "react";
import { useGet, useSend, type Agent } from "../api";
import { useI18n } from "../i18n";
import { useSession } from "../session";
import { Button, Check, Code, Confirm, Empty, Load, Modal, PageHead, Problem, SelectField, Status, TextField, readForm } from "../ui";

interface Adapters {
  adapters: { id: string; name: string; authentication: string; usage_limits: string; billing: string; data_boundary: string; execution_limits: string }[];
  categories: Record<string, string[]>;
  paid_providers_allowed: boolean;
}
const TEAM = ["architecture", "developer", "testing", "review", "security"];

export function AgentsPage() {
  const { t } = useI18n();
  const { can } = useSession();
  const agents = useGet<Agent[]>("/agents", 8000);
  const adapters = useGet<Adapters>("/agents/adapters");
  const [creating, setCreating] = useState(false);
  const create = useSend("/agents");
  const mock = adapters.data?.adapters.some((a) => a.id === "mock");
  const addTeam = async () => {
    for (const category of TEAM)
      await create.mutateAsync({ name: `demo-${category}`, category, provider: "mock", model: "mock-1" }).catch(() => undefined);
    // A second developer whose first call runs out of quota shows a handover without any real provider.
    await create.mutateAsync({ name: "demo-developer-limited", category: "developer", provider: "mock", model: "mock-1", priority: 1, config: { script: ["quota_exhausted"] } }).catch(() => undefined);
  };
  return (
    <>
      <PageHead title={t("Agents")} actions={can("agent.manage") && <Button kind="primary" onClick={() => setCreating(true)}>{t("Add agent")}</Button>} />
      <div className="mb-4"><Problem error={create.error} /></div>
      <Load query={agents} empty={
        <Empty title={t("No agents yet")}>
          <p>{t("Add an agent for a real provider, or start with mock agents. They are free, need no account and return fixed answers.")}</p>
          {can("agent.manage") && mock && <Button className="mt-5" busy={create.isPending} onClick={() => void addTeam()}>{t("Add a mock team")}</Button>}
        </Empty>
      }>
        {(rows) => <ul className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">{rows.map((a) => <AgentCard key={a.id} agent={a} />)}</ul>}
      </Load>
      <Modal title={t("Add agent")} open={creating} onClose={() => setCreating(false)}>{adapters.data && <AgentForm adapters={adapters.data} onDone={() => setCreating(false)} />}</Modal>
    </>
  );
}

function AgentCard({ agent: a }: { agent: Agent }) {
  const i18n = useI18n();
  const { t, label } = i18n;
  const { can } = useSession();
  const update = useSend(`/agents/${a.id}`, "PATCH");
  const remove = useSend(`/agents/${a.id}`, "DELETE");
  const check = useSend(`/agents/${a.id}/health`);
  const row = (name: string, value: React.ReactNode) => <div className="flex justify-between gap-4 border-t border-line py-1.5"><dt className="text-muted">{name}</dt><dd className="text-end">{value}</dd></div>;
  return (
    <li className={`flex flex-col rounded-xl border border-line p-5 ${a.enabled ? "bg-raised" : ""}`}>
      <div className="mb-3 flex items-start justify-between gap-3">
        <div className="min-w-0"><h2 className="font-semibold break-words">{a.name}</h2><p className="text-sm text-muted">{label(a.category)} · {a.provider === "mock" ? t("Mock") : a.provider} · <Code>{a.model}</Code></p></div>
        {a.enabled ? <Status value={a.health_status} /> : <span className="text-sm text-muted">{t("Disabled")}</span>}
      </div>
      <dl className="mb-4 text-sm">
        {row(t("Capabilities"), a.capabilities.map(label).join(", "))}
        {row(t("May"), a.permissions.map(label).join(", "))}
        {row(t("Quota"), a.quota_status === "EXHAUSTED" && a.quota_exhausted_until
          ? <span className="text-warn">{t("Used up until {time}", { time: i18n.dateTime(a.quota_exhausted_until) })}</span>
          : <span title={t("The provider does not tell us what is left.")}>{t("Not reported")}</span>)}
        {row(t("Calls in 24 hours"), a.daily_execution_limit ? t("{used} of {limit}", { used: a.executions_today, limit: a.daily_execution_limit }) : i18n.number(a.executions_today))}
        {row(t("Sees code"), a.data_boundary === "internal" ? t("Inside this deployment") : t("Outside this deployment"))}
        {row(t("Cost"), a.billing === "free" ? t("Free") : a.billing === "paid" ? t("Paid") : t("Unknown"))}
        {row(t("Last call"), a.last_execution_at ? i18n.ago(a.last_execution_at) : t("Never"))}
      </dl>
      {a.health_message && <p className="mb-3 text-[13px] text-muted">{a.health_message}</p>}
      <Problem error={update.error ?? remove.error ?? check.error} />
      <div className="mt-auto flex flex-wrap gap-x-5">
        {can("task.write") && <Button kind="quiet" busy={check.isPending} onClick={() => check.mutate({})}>{t("Check now")}</Button>}
        {can("agent.manage") && (
          <>
            <Button kind="quiet" busy={update.isPending} onClick={() => update.mutate({ enabled: !a.enabled })}>{a.enabled ? t("Disable") : t("Enable")}</Button>
            <Confirm title={t("Remove this agent?")} body={t("Its credential is destroyed. Past executions stay in the history.")} action={t("Remove")} onConfirm={() => remove.mutate({})} trigger={(open) => <Button kind="quiet" className="text-bad" onClick={open}>{t("Remove")}</Button>} />
          </>
        )}
      </div>
    </li>
  );
}

function AgentForm({ adapters, onDone }: { adapters: Adapters; onDone: () => void }) {
  const { t, label } = useI18n();
  const [provider, setProvider] = useState(adapters.adapters[0]!.id);
  const [failure, setFailure] = useState("");
  const [billing, setBilling] = useState("free");
  const create = useSend("/agents");
  const adapter = adapters.adapters.find((a) => a.id === provider)!;
  const real = provider !== "mock";
  return (
    <form className="grid gap-4" onSubmit={(e) => {
      const v = readForm(e);
      create.mutate(
        {
          name: v.name, category: v.category, provider, model: v.model, priority: Number(v.priority),
          config: real ? { base_url: v.base_url } : { script: failure ? [failure] : [] },
          ...(real ? { billing, data_boundary: v.internal ? "internal" : "external", acknowledge_costs: !!v.costs } : {}),
          ...(v.credential ? { credential: v.credential } : {}),
          ...(v.limit ? { daily_execution_limit: Number(v.limit) } : {}),
        },
        { onSuccess: onDone },
      );
    }}>
      <TextField label={t("Name")} name="name" required maxLength={120} />
      <SelectField label={t("Role")} name="category" options={Object.keys(adapters.categories).map((c) => ({ value: c, text: label(c) }))} defaultValue="developer" />
      <SelectField label={t("Provider")} name="provider" value={provider} onChange={setProvider} options={adapters.adapters.map((a) => ({ value: a.id, text: a.id === "mock" ? t("Mock") : a.name }))} hint={<span dir="ltr">{adapter.execution_limits}</span>} />
      <TextField key={provider} label={t("Model")} name="model" ltr required defaultValue={real ? "" : "mock-1"} />
      {real ? (
        <>
          <TextField label={t("Server address")} name="base_url" ltr required placeholder="http://localhost:11434/v1" hint={t("The operator has to allow this host first.")} />
          <TextField label={t("API key")} name="credential" type="password" ltr autoComplete="off" hint={t("Stored encrypted. Leave empty for a server without one.")} />
          <SelectField label={t("Cost")} name="billing" value={billing} onChange={setBilling} options={[{ value: "free", text: t("Free (my own server)") }, { value: "paid", text: t("Paid") }, { value: "unknown", text: t("Unknown") }]} hint={billing !== "free" && !adapters.paid_providers_allowed ? t("This deployment does not allow agents that may cost money.") : undefined} />
          {billing !== "free" && <Check label={t("I know this agent may cost money")} name="costs" required />}
          <Check label={t("The server is inside this deployment")} name="internal" hint={t("Leave this off if code leaves your own infrastructure.")} />
        </>
      ) : (
        <SelectField label={t("Simulate a failure on the first call")} name="failure" value={failure} onChange={setFailure} options={[{ value: "", text: t("No failure") }, ...["quota_exhausted", "rate_limited", "unavailable", "timeout"].map((v) => ({ value: v, text: label(v) }))]} />
      )}
      <div className="grid grid-cols-2 gap-4">
        <TextField label={t("Priority")} name="priority" type="number" ltr defaultValue="100" hint={t("Lower goes first")} />
        <TextField label={t("Daily call limit")} name="limit" type="number" ltr placeholder={t("None")} />
      </div>
      <Problem error={create.error} />
      <Button type="submit" kind="primary" busy={create.isPending}>{t("Add agent")}</Button>
    </form>
  );
}
