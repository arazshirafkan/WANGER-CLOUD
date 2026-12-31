import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { isMoving, shellLine, toArgv, useGet, useSend, type Execution, type Project, type Provider, type Template, type Workspace } from "../api";
import { useI18n } from "../i18n";
import { useSession } from "../session";
import { Button, Check, Code, Confirm, Empty, Facts, Load, Modal, PageHead, Problem, Section, SelectField, Status, Table, TextField, readForm } from "../ui";
import { LogView } from "./executions";

export function WorkspacesPage() {
  const { t } = useI18n();
  return <><PageHead title={t("Workspaces")} /><WorkspaceList /></>;
}

export function WorkspaceList({ projectId }: { projectId?: string }) {
  const i18n = useI18n();
  const { t } = i18n;
  const { can } = useSession();
  const workspaces = useGet<Workspace[]>(`/workspaces${projectId ? `?project_id=${projectId}` : ""}`, (d) => (d?.some((w) => ["CREATING", "RUNNING", "STOPPING", "DELETING"].includes(w.status)) ? 1500 : 10_000));
  const [creating, setCreating] = useState(false);
  return (
    <Section title={projectId ? t("Workspaces") : t("All workspaces")} aside={can("workspace.write") && <Button onClick={() => setCreating(true)}>{t("New workspace")}</Button>}>
      <Load query={workspaces} empty={<Empty title={t("No workspaces yet")}>{t("A workspace is an isolated copy of a branch where commands and agents work.")}</Empty>}>
        {(rows) => (
          <Table label={t("Workspaces")} head={[t("Name"), t("Repository"), t("Runtime"), t("Status"), t("Storage"), t("Last activity")]}>
            {rows.map((w) => (
              <tr key={w.id}>
                <td className="min-w-36"><Link to={`/workspaces/${w.id}`} className="font-medium text-brand hover:underline">{w.name}</Link><span className="block text-[13px] text-muted">{w.project_name}</span></td>
                <td><Code>{w.repository_name}</Code><span className="block"><Code>{w.branch}</Code></span></td>
                <td className="whitespace-nowrap">{i18n.label(w.runtime)}<span className="block text-[13px] text-muted">{w.template_name}</span></td>
                <td><Status value={w.status} /></td>
                <td className="whitespace-nowrap">{w.disk_bytes === null ? "–" : i18n.bytes(w.disk_bytes)}</td>
                <td className="whitespace-nowrap text-muted">{i18n.ago(w.last_activity_at)}</td>
              </tr>
            ))}
          </Table>
        )}
      </Load>
      <Modal title={t("New workspace")} open={creating} onClose={() => setCreating(false)}><WorkspaceForm projectId={projectId} /></Modal>
    </Section>
  );
}

function WorkspaceForm({ projectId }: { projectId?: string }) {
  const { t } = useI18n();
  const { can } = useSession();
  const navigate = useNavigate();
  const projects = useGet<Project[]>("/projects");
  const templates = useGet<Template[]>("/templates");
  const providers = useGet<Provider[]>("/providers");
  const [slug, setSlug] = useState("python");
  const create = useSend<unknown, Workspace>("/workspaces");
  const usable = projects.data?.filter((p) => p.repository) ?? [];
  const runtime = providers.data?.find((p) => p.status === "available")?.id;
  if (!projects.data || !templates.data || !providers.data) return <Load query={projects.data ? (templates.data ? providers : templates) : projects}>{() => null}</Load>;
  return (
    <form className="grid gap-4" onSubmit={(e) => {
      const v = readForm(e);
      create.mutate(
        { project_id: v.project_id, name: v.name, template: slug, runtime: v.runtime, ...(v.branch ? { branch: v.branch } : {}), memory_limit_mb: Number(v.memory), cpu_limit: Number(v.cpu), network_enabled: !!v.network },
        { onSuccess: (w) => navigate(`/workspaces/${w.id}`) },
      );
    }}>
      <TextField label={t("Name")} name="name" required maxLength={120} />
      <SelectField label={t("Project")} name="project_id" required defaultValue={projectId} options={usable.map((p) => ({ value: p.id, text: p.name }))} hint={usable.length ? undefined : t("Create a project with a repository first.")} />
      <SelectField label={t("Template")} name="template" value={slug} onChange={setSlug} options={templates.data.map((x) => ({ value: x.slug, text: `${x.name} (${x.spec.runtime_version})` }))} hint={templates.data.find((x) => x.slug === slug)?.spec.notes} />
      <SelectField label={t("Where it runs")} name="runtime" defaultValue={runtime} options={providers.data.map((p) => ({ value: p.id, text: p.status === "available" ? p.name : `${p.name} (${t("not available")})`, disabled: p.status !== "available" }))} />
      <TextField label={t("Branch")} name="branch" ltr placeholder={t("Project branch")} />
      <div className="grid grid-cols-2 gap-4">
        <SelectField label={t("CPU")} name="cpu" defaultValue="1" options={["0.5", "1", "2", "4"].map((v) => ({ value: v, text: v }))} />
        <SelectField label={t("Memory")} name="memory" defaultValue="1024" options={["512", "1024", "2048", "4096"].map((v) => ({ value: v, text: `${v} MB` }))} />
      </div>
      {can("workspace.manage") && <Check label={t("Allow outbound network")} name="network" hint={t("Needed to install packages. Code in the workspace can then send data out.")} />}
      <Problem error={create.error} />
      <Button type="submit" kind="primary" busy={create.isPending} disabled={!usable.length}>{t("Create workspace")}</Button>
    </form>
  );
}

export function WorkspacePage() {
  const { id } = useParams();
  const i18n = useI18n();
  const { t } = i18n;
  const { can, me } = useSession();
  const navigate = useNavigate();
  const path = `/workspaces/${id}`;
  const ws = useGet<Workspace>(path, (d) => (isMoving(d?.status) ? 1500 : 6000));
  const events = useGet<{ id: string; created_at: string; kind: string; message: string }[]>(`${path}/events`, 2500);
  const act = useSend<{ action: string }>((b) => `${path}/${b.action}`);
  const remove = useSend(path, "DELETE");
  return (
    <Load query={ws}>
      {(w) => {
        const control = can("workspace.manage") || (can("workspace.write") && w.owner_id === me.user.id);
        const usable = ["READY", "IDLE", "RUNNING"].includes(w.status);
        return (
          <>
            <PageHead back={{ to: "/workspaces", text: t("Workspaces") }} title={w.name} meta={<><Status value={w.status} /><Link to={`/projects/${w.project_id}`} className="text-brand hover:underline">{w.project_name}</Link></>}
              actions={control && (
                <>
                  {w.status === "STOPPED" && <Button kind="primary" busy={act.isPending} onClick={() => act.mutate({ action: "start" })}>{t("Start")}</Button>}
                  {["READY", "IDLE"].includes(w.status) && <><Button busy={act.isPending} onClick={() => act.mutate({ action: "restart" })}>{t("Restart")}</Button><Button busy={act.isPending} onClick={() => act.mutate({ action: "stop" })}>{t("Stop")}</Button></>}
                  <Confirm title={t("Delete this workspace?")} body={t("Every file in it is removed, including changes that were not published. This cannot be undone.")} action={t("Delete workspace")}
                    onConfirm={() => remove.mutate({}, { onSuccess: () => navigate("/workspaces") })} trigger={(open) => <Button kind="danger" disabled={w.status === "RUNNING"} onClick={open}>{t("Delete")}</Button>} />
                </>
              )} />
            <div className="mb-6 grid gap-3">
              <Problem error={act.error ?? remove.error} />
              {w.status_message && <p role="alert" className="rounded-md border border-bad px-3 py-2 text-sm text-bad" dir="auto">{w.status_message}</p>}
            </div>
            <div className="mb-10">
              <Facts items={[
                [t("Repository"), <Code>{w.repository_name}</Code>],
                [t("Branch"), <Code>{w.branch}{w.base_commit && ` @ ${w.base_commit.slice(0, 7)}`}</Code>],
                [t("Runtime"), `${i18n.label(w.runtime)} · ${w.template_name}`],
                [t("Limits"), `${i18n.number(w.cpu_limit)} CPU · ${i18n.bytes(w.memory_limit_mb * 1024 ** 2)}`],
                [t("Network"), w.network_enabled ? t("Outbound allowed") : w.runtime === "local" ? t("Not isolated") : t("None")],
                [t("Time spent running"), i18n.duration(w.active_seconds * 1000)],
              ]} />
            </div>
            {can("workspace.exec") && <Terminal workspace={w} usable={usable} />}
            <Section title={t("Activity")}>
              <Load query={events}>
                {(rows) => <ol className="text-sm">{rows.map((e) => <li key={e.id} className="flex flex-wrap gap-x-4 border-b border-line py-2"><time className="w-44 flex-none text-muted">{i18n.dateTime(e.created_at)}</time><span className="font-medium">{i18n.label(e.kind)}</span><span dir="auto" className="text-muted">{e.message}</span></li>)}</ol>}
              </Load>
            </Section>
          </>
        );
      }}
    </Load>
  );
}

function Terminal({ workspace, usable }: { workspace: Workspace; usable: boolean }) {
  const i18n = useI18n();
  const { t } = i18n;
  const executions = useGet<Execution[]>(`/executions?workspace_id=${workspace.id}&limit=30`, (d) => (d?.some((e) => isMoving(e.status)) ? 1000 : 5000));
  const run = useSend<unknown, Execution>(`/workspaces/${workspace.id}/commands`);
  const [line, setLine] = useState("");
  const [shown, show] = useState<string | null>(null);
  const commands = executions.data?.filter((e) => e.kind === "command") ?? [];
  const current = commands.find((e) => e.id === shown) ?? commands[0];

  useEffect(() => { if (run.data) show(run.data.id); }, [run.data]);
  return (
    <Section title={t("Commands")}>
      <form className="flex flex-wrap gap-2 sm:flex-nowrap" onSubmit={(e) => { e.preventDefault(); if (line.trim()) run.mutate({ argv: toArgv(line) }, { onSuccess: () => setLine("") }); }}>
        <input value={line} onChange={(e) => setLine(e.target.value)} dir="ltr" aria-label={t("Command")} placeholder="ls -la" autoComplete="off" spellCheck={false} className="field code" disabled={!usable} />
        <Button type="submit" kind="primary" disabled={!usable} busy={run.isPending}>{t("Run")}</Button>
      </form>
      <p className="mt-2 text-[13px] text-muted">{t("Each command runs in a fresh process. Files are kept, running programs are not.")}</p>
      <div className="mt-2"><Problem error={run.error} /></div>
      {current && (
        <div className="mt-4 grid gap-5 lg:grid-cols-[minmax(0,1fr)_260px]">
          <div className="min-w-0"><LogView execution={current} /></div>
          <ul aria-label={t("Earlier commands")} className="max-h-96 overflow-y-auto border-t border-line text-sm">
            {commands.map((e) => (
              <li key={e.id}>
                <button type="button" onClick={() => show(e.id)} aria-pressed={current.id === e.id} className={`w-full border-b border-line px-2 py-2 text-start ${current.id === e.id ? "bg-raised" : "hover:bg-raised"}`}>
                  <bdi dir="ltr" className="code block truncate">{shellLine(e.argv)}</bdi><Status value={e.status} />
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Section>
  );
}
