import { useState } from "react";
import { Link, useParams } from "react-router";
import { isMoving, useGet, useSend, type Agent, type Approval, type Execution, type Run, type Step, type Task, type TaskEvent } from "../api";
import { Track } from "../flow";
import { useI18n } from "../i18n";
import { useSession } from "../session";
import { Button, Check, Code, Load, Modal, PageHead, Problem, Section, SelectField, Status, TextField, readForm } from "../ui";
import { ExecutionTable } from "./overview";
import { TaskActions } from "./tasks";

export function RunPage() {
  const { id } = useParams();
  const i18n = useI18n();
  const { t, label } = i18n;
  const { can } = useSession();
  const run = useGet<Run>(`/orchestration/runs/${id}`, (d) => (!d || isMoving(d.status) ? 1000 : 4000));
  const [chosen, choose] = useState<string>();
  const task = useGet<Task>(run.data ? `/tasks/${run.data.task_id}` : null, 3000);
  const approvals = useGet<Approval[]>(`/approvals?run_id=${id}`, 3000);
  const executions = useGet<Execution[]>(`/executions?run_id=${id}`, 3000);
  const pending = approvals.data?.find((a) => a.status === "PENDING");
  return (
    <Load query={run}>
      {(r) => {
        const active = r.steps.find((s) => s.id === chosen)
          ?? r.steps.find((s) => ["FAILED", "WAITING_FOR_AGENT"].includes(s.status)) ?? r.steps.find((s) => s.status === "RUNNING") ?? r.steps.find((s) => s.status === "SUCCEEDED" && s.result?.files?.length) ?? [...r.steps].reverse().find((s) => s.status === "SUCCEEDED") ?? r.steps[0]!;
        return (
          <>
            <PageHead back={{ to: `/projects/${r.project_id}`, text: t("Project") }} title={<bdi>{r.task_title}</bdi>}
              meta={<><Status value={r.status} /><span>{t("Run {n}", { n: r.number })}</span><span>{label(r.workflow)}</span><span>{i18n.ago(r.created_at)}</span>{r.workspace_id && <Link className="text-brand hover:underline" to={`/workspaces/${r.workspace_id}`}>{t("Open the workspace")}</Link>}</>}
              actions={task.data && can("task.write") && <TaskActions task={task.data} />} />
            {r.error_message && <p role="alert" dir="auto" className="mb-6 rounded-md border border-bad px-4 py-3 text-sm whitespace-pre-wrap text-bad">{r.error_category && <strong className="block">{label(r.error_category)}</strong>}{r.error_message}</p>}
            <div className="mb-8"><Track run={r} selected={active.id} onSelect={choose} /></div>
            {r.degraded.length > 0 && (
              <div className="mb-8 rounded-lg border border-warn px-4 py-3 text-sm"><strong className="text-warn">{t("Reduced capability")}</strong><ul className="mt-1 list-disc ps-5" dir="ltr">{[...new Set(r.degraded)].map((d) => <li key={d}>{d}</li>)}</ul></div>
            )}
            {pending && <ApprovalPanel id={pending.id} />}
            {r.status === "SUCCEEDED" && <PublishPanel run={r} />}
            <div className="grid gap-x-10 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
              <StepPanel run={r} step={active} />
              <Timeline run={r} />
            </div>
            <Section title={t("Executions")}><Load query={executions} empty={<p className="text-muted">{t("Nothing has been executed yet.")}</p>}>{(rows) => <ExecutionTable rows={rows} />}</Load></Section>
          </>
        );
      }}
    </Load>
  );
}

function StepPanel({ run, step }: { run: Run; step: Step }) {
  const { t, label } = useI18n();
  const { can } = useSession();
  const agents = useGet<Agent[]>(step.status === "WAITING_FOR_AGENT" ? "/agents" : null);
  const assign = useSend(`/orchestration/runs/${run.id}/steps/${step.id}/assign`);
  const test = step.data.test;
  return (
    <Section title={label(step.key)} aside={<Status value={step.status} />}>
      <div className="grid gap-4 text-[15px]">
        {step.agent_name && <p className="text-sm text-muted">{t("Handled by {agent}", { agent: step.agent_name })}{step.attempts > 0 && ` · ${t("{n} failed attempts", { n: step.attempts })}`}</p>}
        {step.status === "WAITING_FOR_AGENT" && (
          <div className="grid gap-3 rounded-lg border border-warn p-4">
            <p>{t("No compatible agent is free. Finished work is saved, and the step continues by itself once an agent is available.")}</p>
            {can("task.write") && !!agents.data?.length && (
              <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => assign.mutate({ agent_id: readForm(e).agent })}>
                <div className="min-w-48 flex-1"><SelectField label={t("Give it to")} name="agent" options={agents.data.map((a) => ({ value: a.id, text: a.name }))} /></div>
                <Button type="submit" busy={assign.isPending}>{t("Assign")}</Button>
              </form>
            )}
            <Problem error={assign.error} />
          </div>
        )}
        {step.error_message && step.status !== "SUCCEEDED" && <p dir="auto" className="text-sm whitespace-pre-wrap text-bad">{step.error_message}</p>}
        {step.kind !== "approval" && step.result?.summary && <p dir="auto">{step.result.summary}</p>}
        {!!step.result?.plan?.length && <ol className="list-decimal ps-5" dir="auto">{step.result.plan.map((p, i) => <li key={i}>{p}</li>)}</ol>}
        {!!step.result?.files?.length && <ul>{step.result.files.map((f) => <li key={f}><Code>{f}</Code></li>)}</ul>}
        {step.result?.findings?.map((f, i) => <p key={i} dir="auto"><strong>{label(f.severity)}:</strong> {f.message}</p>)}
        {test && (test.status === "not_configured" ? <p className="text-warn">{t("The project has no test command, so nothing was tested.")}</p> : (
          <div><p className="mb-2"><Status value={test.status} /> <span className="text-sm text-muted">{t("Exit code {code}", { code: String(test.exit_code) })}</span></p><pre dir="ltr" tabIndex={0} className="code max-h-72 overflow-auto rounded-lg border border-line bg-raised p-4">{test.output}</pre></div>
        ))}
        {!step.result && !step.error_message && !test && step.status !== "WAITING_FOR_AGENT" && <p className="text-muted">{t("Nothing to show yet.")}</p>}
      </div>
    </Section>
  );
}

function Timeline({ run }: { run: Run }) {
  const i18n = useI18n();
  const { t, label, arrow } = i18n;
  const { can } = useSession();
  const events = useGet<TaskEvent[]>(`/tasks/${run.task_id}/events`, 2500);
  const comment = useSend(`/tasks/${run.task_id}/comments`);
  const text = (e: TaskEvent) => {
    const d = e.data as Record<string, string>;
    const key = run.steps.find((s) => s.id === e.step_id)?.key;
    const step = key ? label(key) : "";
    if (e.kind === "status") return label(d.old!) + arrow + label(d.new!);
    if (e.kind === "agent_assigned") return t("{step} given to {agent}", { step, agent: d.agent! });
    if (step && e.kind === "step_succeeded") return t("{step} finished", { step });
    if (step && e.kind === "step_failed") return `${t("{step} failed", { step })}: ${label(d.category!)}`;
    if (step && e.kind === "step_retry") return `${t("{step} is tried again", { step })}: ${label(d.category!)}`;
    if (step && e.kind === "waiting_for_agent") return t("{step} waits for an agent", { step });
    if (e.kind === "approval_requested") return t("A person has to decide");
    if (e.kind === "approval_decided") return `${t("Decision")}: ${label(d.decision!)}${e.message ? ` · ${e.message}` : ""}`;
    if (e.kind === "tests_passed" || e.kind === "tests_failed") return label(e.kind);
    if (e.kind === "pull_request") return t("Pull request opened");
    if (e.kind === "agent_handoff") return t("{from} handed over to {to}: {reason}", { from: d.from_agent!, to: d.to_agent!, reason: label(d.reason!) });
    if (e.kind === "comment") return `${d.author}: ${e.message}`;
    return e.message || label(e.kind);
  };
  return (
    <Section title={t("History")}>
      <Load query={events}>
        {(rows) => (
          <ol tabIndex={0} aria-label={t("History")} className="max-h-[420px] overflow-y-auto border-y border-line text-sm">
            {[...rows].reverse().map((e) => (
              <li key={e.id} className="flex gap-3 border-b border-line py-2 last:border-b-0"><time className="w-20 flex-none text-muted">{i18n.time(e.created_at)}</time><span dir="auto" className={`min-w-0 break-words ${e.kind === "agent_handoff" ? "font-semibold text-warn" : ""}`}>{text(e)}</span></li>
            ))}
          </ol>
        )}
      </Load>
      {can("task.comment") && (
        <form className="mt-4 grid gap-2" onSubmit={(e) => { const form = e.currentTarget; comment.mutate({ message: readForm(e).message }, { onSuccess: () => form.reset() }); }}>
          <TextField label={t("Comment")} name="message" required maxLength={4000} />
          <Button type="submit" busy={comment.isPending} className="justify-self-start">{t("Add comment")}</Button><Problem error={comment.error} />
        </form>
      )}
    </Section>
  );
}

export function Diff({ patch }: { patch: string }) {
  const { t } = useI18n();
  return (
    <div dir="ltr" tabIndex={0} role="region" aria-label={t("Change")} className="max-h-[520px] overflow-auto rounded-lg border border-line font-mono text-[13px]">
      <div className="min-w-max py-2">
        {patch.split("\n").map((line, i) => {
          const file = line.startsWith("diff --git");
          const tone = file ? "mt-2 border-y border-line bg-raised font-semibold" : line.startsWith("+") && !line.startsWith("+++") ? "bg-ok/12 text-ok" : line.startsWith("-") && !line.startsWith("---") ? "bg-bad/12 text-bad" : line.startsWith("@@") ? "text-brand" : "";
          return <div key={i} className={`px-4 whitespace-pre ${tone}`}>{line || " "}</div>;
        })}
      </div>
    </div>
  );
}

function ApprovalPanel({ id }: { id: string }) {
  const { t, label, number } = useI18n();
  const { can } = useSession();
  const approval = useGet<Approval>(`/approvals/${id}`);
  const decide = useSend(`/approvals/${id}`);
  const [comment, setComment] = useState("");
  const send = (decision: string) => decide.mutate({ decision, comment });
  return (
    <Section title={t("Your decision")}>
      <Load query={approval}>
        {(a) => (
          <div className="grid gap-4 rounded-xl border border-warn p-5">
            {a.kind === "agent_failover" ? (
              <p>{t("{agent} would take over because of: {reason}. It sends project files outside this deployment. The previous agent did not.", { agent: a.details.agent ?? "", reason: label(a.details.reason ?? "") })}</p>
            ) : (
              <>
                <p className="flex flex-wrap gap-x-5 text-sm">
                  <span>{t("{n} files", { n: a.details.files?.length ?? 0 })}</span>
                  <span className="text-ok">+{number(a.details.added ?? 0)}</span><span className="text-bad">−{number(a.details.removed ?? 0)}</span>
                  <span>{t("Tests")}: {label(a.details.tests ?? "unknown")}</span>
                </p>
                {!!a.details.privileged_paths?.length && <p className="text-sm text-bad">{t("This change edits build or deployment files that can run with extra rights:")} <Code>{a.details.privileged_paths.join(", ")}</Code></p>}
                {a.patch ? <Diff patch={a.patch} /> : <p className="text-muted">{t("The run changed no files.")}</p>}
                <p className="text-[13px] text-muted">{t("Exactly this change can be published later. Nothing is published by approving.")}</p>
              </>
            )}
            {can("approval.decide") ? (
              <>
                <TextFieldControlled label={t("Comment")} value={comment} onChange={setComment} />
                <Problem error={decide.error} />
                <div className="flex flex-wrap gap-2">
                  <Button kind="primary" busy={decide.isPending} onClick={() => send("approve")}>{t("Approve")}</Button>
                  {a.kind === "change" && <Button busy={decide.isPending} disabled={!comment.trim()} onClick={() => send("request_changes")}>{t("Request changes")}</Button>}
                  <Button kind="danger" busy={decide.isPending} onClick={() => send("reject")}>{t("Reject")}</Button>
                </div>
              </>
            ) : <p className="text-sm text-muted">{t("Your role cannot decide this.")}</p>}
          </div>
        )}
      </Load>
    </Section>
  );
}
function TextFieldControlled({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) {
  return <label className="grid gap-1.5 text-sm font-medium">{label}<textarea dir="auto" rows={2} value={value} onChange={(e) => onChange(e.target.value)} className="field font-normal" /></label>;
}

function PublishPanel({ run }: { run: Run }) {
  const { t } = useI18n();
  const { can } = useSession();
  const [open, setOpen] = useState(false);
  const publish = useSend(`/orchestration/runs/${run.id}/pull-request`);
  if (run.pull_request?.number)
    return (
      <p className="mb-8 rounded-xl border border-ok px-5 py-4">
        {t("Pull request #{n} is open from", { n: run.pull_request.number })} <Code>{run.pull_request.branch}</Code>. {run.pull_request.url?.startsWith("https://") ? <a className="text-brand underline" href={run.pull_request.url} target="_blank" rel="noreferrer">{t("View on GitHub")}</a> : t("It exists only in the demo repository.")}
      </p>
    );
  if (!can("repository.publish")) return null;
  return (
    <div className="mb-8 flex flex-wrap items-center justify-between gap-4 rounded-xl border border-ok px-5 py-4">
      <p>{t("The change is approved and not published yet.")}</p>
      <Button kind="primary" onClick={() => setOpen(true)}>{t("Create pull request")}</Button>
      <Modal title={t("Create pull request")} open={open} onClose={() => setOpen(false)}>
        <form className="grid gap-4" onSubmit={(e) => { const v = readForm(e); publish.mutate({ branch: v.branch, title: v.title, body: v.body, confirm: true }, { onSuccess: () => setOpen(false) }); }}>
          <TextField label={t("New branch")} name="branch" ltr required defaultValue={`wanger/run-${run.id.slice(0, 8)}`} />
          <TextField label={t("Title")} name="title" required maxLength={200} defaultValue={run.task_title} />
          <TextField label={t("Description")} name="body" multiline />
          <Check label={t("Push this branch and open the pull request")} required name="confirm" hint={t("It is never merged automatically.")} />
          <Problem error={publish.error} />
          <Button type="submit" kind="primary" busy={publish.isPending}>{t("Create pull request")}</Button>
        </form>
      </Modal>
    </div>
  );
}
