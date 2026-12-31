import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { isMoving, useGet, useSend, type Agent, type Project, type Task, type Workspace } from "../api";
import type { Text } from "../fa";
import { useI18n } from "../i18n";
import { useSession } from "../session";
import { Button, Check, Confirm, Empty, Load, Modal, PageHead, Problem, Section, SelectField, Status, Table, TextField, readForm } from "../ui";

export function TasksPage() {
  const { t } = useI18n();
  return <><PageHead title={t("Tasks")} /><TaskList /></>;
}

const PRIORITY: Text[] = ["Urgent", "High", "Normal", "Low", "Someday"];

export function TaskList({ projectId }: { projectId?: string }) {
  const i18n = useI18n();
  const { t } = i18n;
  const { can } = useSession();
  const tasks = useGet<Task[]>(`/tasks${projectId ? `?project_id=${projectId}` : ""}`, (d) => (d?.some((x) => isMoving(x.status)) ? 2000 : 8000));
  const [creating, setCreating] = useState(false);
  return (
    <Section title={projectId ? t("Tasks") : t("All tasks")} aside={can("task.write") && <Button kind="primary" onClick={() => setCreating(true)}>{t("New task")}</Button>}>
      <Load query={tasks} empty={<Empty title={t("No tasks yet")}>{t("Describe a change. Agents plan, write, test and review it, then you decide.")}</Empty>}>
        {(rows) => (
          <Table label={t("Tasks")} head={[t("Task"), t("Status"), t("Priority"), t("Created"), ""]}>
            {rows.map((task) => (
              <tr key={task.id}>
                <td className="min-w-56">
                  {task.latest_run_id ? <Link to={`/runs/${task.latest_run_id}`} className="font-medium text-brand hover:underline" dir="auto">{task.title}</Link> : <span className="font-medium" dir="auto">{task.title}</span>}
                  <span className="block text-[13px] text-muted">{task.project_name}</span>
                </td>
                <td className="min-w-40"><Status value={task.status} />{task.status_reason && <span className="block max-w-72 text-[13px] text-muted" dir="auto">{task.status_reason.split("\n")[0]}</span>}</td>
                <td>{t(PRIORITY[task.priority] ?? "Normal")}</td>
                <td className="whitespace-nowrap text-muted">{i18n.ago(task.created_at)}</td>
                <td className="text-end">{can("task.write") && <TaskActions task={task} />}</td>
              </tr>
            ))}
          </Table>
        )}
      </Load>
      <Modal title={t("New task")} open={creating} onClose={() => setCreating(false)}><TaskForm projectId={projectId} onDone={() => setCreating(false)} /></Modal>
    </Section>
  );
}

export function TaskActions({ task }: { task: Task }) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const submit = useSend<unknown, Task>(`/tasks/${task.id}/submit`);
  const cancel = useSend(`/tasks/${task.id}/cancel`);
  const retry = useSend<{ mode: string }, Task>(`/tasks/${task.id}/retry`);
  const open = { onSuccess: (x: Task) => { if (x.latest_run_id) navigate(`/runs/${x.latest_run_id}`); } };
  const stopped = ["FAILED", "CANCELLED", "BLOCKED"].includes(task.status) && task.latest_run_id;
  return (
    <div className="inline-flex flex-wrap items-center justify-end gap-2">
      {["DRAFT", "READY"].includes(task.status) && <Button busy={submit.isPending} onClick={() => submit.mutate({}, open)}>{t("Start")}</Button>}
      {stopped && <><Button busy={retry.isPending} onClick={() => retry.mutate({ mode: "resume" }, open)}>{t("Resume")}</Button><Button busy={retry.isPending} onClick={() => retry.mutate({ mode: "restart" }, open)}>{t("Start over")}</Button></>}
      {["QUEUED", "RUNNING", "WAITING_FOR_AGENT", "WAITING_FOR_APPROVAL"].includes(task.status) && (
        <Confirm title={t("Cancel this task?")} body={t("Finished steps are kept, so you can resume it later.")} action={t("Cancel task")} onConfirm={() => cancel.mutate({})} trigger={(show) => <Button busy={cancel.isPending} onClick={show}>{t("Cancel")}</Button>} />
      )}
      <Problem error={submit.error ?? retry.error ?? cancel.error} />
    </div>
  );
}

function TaskForm({ projectId, onDone }: { projectId?: string; onDone: () => void }) {
  const { t, label, arrow } = useI18n();
  const navigate = useNavigate();
  const projects = useGet<Project[]>("/projects");
  const workspaces = useGet<Workspace[]>("/workspaces");
  const agents = useGet<Agent[]>("/agents");
  const tasks = useGet<Task[]>("/tasks");
  const workflows = useGet<{ id: string; steps: { key: string }[] }[]>("/orchestration/workflows");
  const [picked, pick] = useState(projectId ?? "");
  const [workflow, setWorkflow] = useState("standard");
  const create = useSend<unknown, Task>("/tasks");
  const project = picked || projects.data?.[0]?.id || "";
  const usable = workspaces.data?.filter((w) => w.project_id === project && ["READY", "IDLE", "RUNNING"].includes(w.status)) ?? [];
  const others = tasks.data?.filter((x) => x.project_id === project && !["SUCCEEDED", "CANCELLED"].includes(x.status)) ?? [];
  const steps = workflows.data?.find((w) => w.id === workflow)?.steps.map((s) => label(s.key)).join(arrow);
  return (
    <form className="grid gap-4" onSubmit={(e) => {
      const v = readForm(e);
      create.mutate(
        { project_id: project, workspace_id: v.workspace_id || null, title: v.title, description: v.description, workflow, priority: Number(v.priority), depends_on: v.after ? [v.after] : [], submit: !!v.submit },
        { onSuccess: (x) => { onDone(); if (x.latest_run_id) navigate(`/runs/${x.latest_run_id}`); } },
      );
    }}>
      <TextField label={t("What should change?")} name="title" required maxLength={200} />
      <TextField label={t("Details")} name="description" multiline hint={t("Agents see this text. Leave out passwords and keys.")} />
      {!projectId && <SelectField label={t("Project")} name="project" value={project} onChange={pick} options={(projects.data ?? []).map((p) => ({ value: p.id, text: p.name }))} />}
      <SelectField key={project} label={t("Workspace")} name="workspace_id" options={usable.map((w) => ({ value: w.id, text: w.name }))} hint={workspaces.data && !usable.length ? t("This project has no ready workspace. Create one first.") : undefined} />
      <SelectField label={t("Workflow")} name="workflow" value={workflow} onChange={setWorkflow} options={(workflows.data ?? []).map((w) => ({ value: w.id, text: label(w.id) }))} hint={steps} />
      <div className="grid grid-cols-2 gap-4">
        <SelectField label={t("Priority")} name="priority" defaultValue="2" options={PRIORITY.map((p, i) => ({ value: String(i), text: t(p) }))} />
        <SelectField label={t("Start after")} name="after" options={[{ value: "", text: t("Nothing") }, ...others.map((x) => ({ value: x.id, text: x.title }))]} />
      </div>
      {agents.data?.length === 0 && <p className="text-sm text-warn">{t("There are no agents yet, so the task will wait for one.")}</p>}
      <Check label={t("Start right away")} name="submit" defaultChecked />
      <Problem error={create.error} />
      <Button type="submit" kind="primary" busy={create.isPending} disabled={!project}>{t("Create task")}</Button>
    </form>
  );
}
