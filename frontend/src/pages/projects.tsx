import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { shellLine, toArgv, useGet, useSend, type Connection, type Project, type Repository } from "../api";
import { useI18n } from "../i18n";
import { useSession } from "../session";
import { Button, Check, Code, Confirm, Empty, Facts, Load, Modal, PageHead, Problem, Section, SelectField, Status, Table, TextField, readForm } from "../ui";
import { TaskList } from "./tasks";
import { WorkspaceList } from "./workspaces";

export function ProjectsPage() {
  const { t } = useI18n();
  const { can } = useSession();
  const projects = useGet<Project[]>("/projects");
  const [creating, setCreating] = useState(false);
  const add = can("project.create") && <Button kind="primary" onClick={() => setCreating(true)}>{t("New project")}</Button>;
  return (
    <>
      <PageHead title={t("Projects")} actions={add} />
      <Load query={projects} empty={<Empty title={t("No projects yet")}>{t("A project ties a repository to its workspaces, tasks and context.")}</Empty>}>
        {(rows) => (
          <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {rows.map((p) => (
              <li key={p.id}>
                <Link to={`/projects/${p.id}`} className="block h-full rounded-xl border border-line bg-raised p-5 hover:border-brand">
                  <span className="text-lg font-semibold">{p.name}</span>
                  <span className="mt-1 line-clamp-2 block text-sm text-muted">{p.description || t("No description")}</span>
                  <span className="mt-4 block text-sm">{p.repository ? <Code>{p.repository.full_name} · {p.branch}</Code> : <span className="text-warn">{t("No repository")}</span>}</span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Load>
      <Modal title={t("New project")} open={creating} onClose={() => setCreating(false)}><ProjectForm onDone={() => setCreating(false)} /></Modal>
    </>
  );
}

function ProjectForm({ project, onDone }: { project?: Project; onDone: () => void }) {
  const { t } = useI18n();
  const { can } = useSession();
  const navigate = useNavigate();
  const repositories = useGet<Repository[]>("/repositories");
  const send = useSend<unknown, Project>(project ? `/projects/${project.id}` : "/projects", project ? "PATCH" : "POST");
  return (
    <form className="grid gap-4" onSubmit={(e) => {
      const v = readForm(e);
      send.mutate(
        {
          name: v.name, description: v.description, repository_id: v.repository_id || null, test_command: toArgv(v.test ?? ""),
          visibility: v.restricted ? "restricted" : "organization", allow_external_agents: !!v.external, ...(v.branch ? { branch: v.branch } : {}),
        },
        { onSuccess: (p) => { onDone(); if (!project) navigate(`/projects/${p.id}`); } },
      );
    }}>
      <TextField label={t("Name")} name="name" required maxLength={120} defaultValue={project?.name} />
      <TextField label={t("Description")} name="description" multiline defaultValue={project?.description} />
      <SelectField key={repositories.data?.length} label={t("Repository")} name="repository_id" defaultValue={project?.repository?.id ?? repositories.data?.[0]?.id ?? ""}
        hint={!repositories.data?.length ? <Link to="/settings" className="text-brand underline">{t("Connect a repository in Settings first")}</Link> : undefined}
        options={[{ value: "", text: t("No repository") }, ...(repositories.data ?? []).map((r) => ({ value: r.id, text: r.full_name }))]} />
      <TextField label={t("Branch")} name="branch" ltr defaultValue={project?.branch} placeholder={t("Default branch")} />
      <TextField label={t("Test command")} name="test" ltr defaultValue={project ? shellLine(project.test_command) : ""} placeholder="python -m unittest discover" hint={t("Its exit code decides whether a change passes. Without one, nothing is tested.")} />
      <Check label={t("Only people I add can see this project")} name="restricted" defaultChecked={project?.visibility === "restricted"} />
      {can("project.manage") && <Check label={t("Allow agents that send code to an outside provider")} name="external" defaultChecked={project?.allow_external_agents} hint={t("Off means only agents inside this deployment see the code.")} />}
      <Problem error={send.error} />
      <Button type="submit" kind="primary" busy={send.isPending}>{project ? t("Save") : t("Create project")}</Button>
    </form>
  );
}

export function ProjectPage() {
  const { id } = useParams();
  const { t } = useI18n();
  const { can } = useSession();
  const navigate = useNavigate();
  const project = useGet<Project>(`/projects/${id}`);
  const archive = useSend(`/projects/${id}/archive`);
  const [editing, setEditing] = useState(false);
  return (
    <Load query={project}>
      {(p) => (
        <>
          <PageHead back={{ to: "/projects", text: t("Projects") }} title={p.name} meta={p.description}
            actions={can("project.manage") && (
              <>
                <Button onClick={() => setEditing(true)}>{t("Edit")}</Button>
                <Confirm title={t("Archive this project?")} body={t("It disappears from every list. Its history is kept.")} action={t("Archive")} busy={archive.isPending}
                  onConfirm={() => archive.mutate({}, { onSuccess: () => navigate("/projects") })} trigger={(open) => <Button kind="danger" onClick={open}>{t("Archive")}</Button>} />
              </>
            )} />
          <Problem error={archive.error} />
          <div className="mb-10">
            <Facts items={[
              [t("Repository"), p.repository ? <Code>{p.repository.full_name}</Code> : t("No repository")],
              [t("Branch"), <Code>{p.branch}</Code>],
              [t("Test command"), p.test_command.length ? <Code>{shellLine(p.test_command)}</Code> : <span className="text-warn">{t("Not set")}</span>],
              [t("Outside agents"), p.allow_external_agents ? t("Allowed") : t("Not allowed")],
              [t("Visible to"), p.visibility === "restricted" ? t("Added people") : t("Whole organization")],
            ]} />
          </div>
          <TaskList projectId={p.id} />
          <WorkspaceList projectId={p.id} />
          {p.repository && <RepositoryPanel project={p} />}
          <ContextPanel projectId={p.id} />
          <Modal title={t("Edit project")} open={editing} onClose={() => setEditing(false)}><ProjectForm project={p} onDone={() => setEditing(false)} /></Modal>
        </>
      )}
    </Load>
  );
}

function RepositoryPanel({ project }: { project: Project }) {
  const i18n = useI18n();
  const { t } = i18n;
  const base = `/projects/${project.id}/repository`;
  const [branch, setBranch] = useState(project.branch);
  const branches = useGet<{ name: string; commit: string }[]>(`${base}/branches`);
  const commits = useGet<{ sha: string; message: string; author: string; date: string }[]>(`${base}/commits?branch=${encodeURIComponent(branch)}`);
  const pulls = useGet<{ number: number; title: string; state: string; head: string; url: string }[]>(`${base}/pulls`);
  const ci = useGet<{ state: string; checks: { name: string; status: string; conclusion: string | null }[] }>(`${base}/ci?ref=${encodeURIComponent(branch)}`);
  return (
    <Section title={t("Repository")}>
      <div className="mb-4 max-w-xs">
        <SelectField label={t("Branch")} name="view-branch" value={branch} onChange={setBranch} options={(branches.data ?? [{ name: branch, commit: "" }]).map((b) => ({ value: b.name, text: b.name }))} />
      </div>
      <div className="grid gap-x-10 gap-y-6 lg:grid-cols-2">
        <div className="min-w-0">
          <h3 className="mb-2 font-semibold">{t("Commits")}</h3>
          <Load query={commits}>
            {(rows) => (
              <ul className="divide-y divide-line border-y border-line text-sm">
                {rows.slice(0, 8).map((c) => (
                  <li key={c.sha} className="flex justify-between gap-4 py-2.5"><span className="min-w-0 truncate" dir="auto">{c.message}</span><span className="flex-none text-muted"><Code>{c.sha.slice(0, 7)}</Code> {i18n.ago(c.date)}</span></li>
                ))}
              </ul>
            )}
          </Load>
        </div>
        <div className="min-w-0">
          <h3 className="mb-2 font-semibold">{t("Pull requests")}</h3>
          <Load query={pulls} empty={<p className="text-sm text-muted">{t("No pull requests.")}</p>}>
            {(rows) => (
              <ul className="divide-y divide-line border-y border-line text-sm">
                {rows.slice(0, 8).map((p) => (
                  <li key={p.number} className="flex justify-between gap-4 py-2.5">
                    <span className="min-w-0 truncate">#{p.number} {p.url.startsWith("https://") ? <a href={p.url} target="_blank" rel="noreferrer" className="text-brand hover:underline">{p.title}</a> : p.title}</span>
                    <span className="text-muted">{i18n.label(p.state)}</span>
                  </li>
                ))}
              </ul>
            )}
          </Load>
          <h3 className="mt-6 mb-2 font-semibold">{t("Checks")}</h3>
          <Load query={ci}>
            {(c) => c.checks.length ? (
              <ul className="text-sm">{c.checks.map((x) => <li key={x.name} className="flex justify-between gap-4 py-1"><span>{x.name}</span><span className="text-muted">{i18n.label(x.conclusion ?? x.status)}</span></li>)}</ul>
            ) : <p className="text-sm text-muted">{t("No checks on this branch.")}</p>}
          </Load>
        </div>
      </div>
    </Section>
  );
}

interface ProjectContext { objective: string; decisions: string[]; blockers: string[]; file_references: string[]; history: { run_id: string; at: string; title: string; status: string; tests: string | null }[] }
const lines = (text = "") => text.split("\n").map((l) => l.trim()).filter(Boolean);

function ContextPanel({ projectId }: { projectId: string }) {
  const i18n = useI18n();
  const { t } = i18n;
  const { can } = useSession();
  const context = useGet<ProjectContext>(`/projects/${projectId}/context`);
  const save = useSend(`/projects/${projectId}/context`, "PATCH");
  const clear = useSend(`/projects/${projectId}/context/history`, "DELETE");
  const [editing, setEditing] = useState(false);
  const list = (title: string, items: string[]) => (
    <div className="min-w-0"><h3 className="text-sm text-muted">{title}</h3>{items.length ? <ul className="mt-1 list-disc ps-5">{items.map((x, i) => <li key={i} dir="auto" className="break-words">{x}</li>)}</ul> : <p>–</p>}</div>
  );
  return (
    <Section title={t("Context")} aside={
      <div className="flex gap-4">
        <a href={`/api/v1/projects/${projectId}/export`} download={`project-${projectId}.json`} className="inline-flex min-h-10 items-center text-sm font-semibold text-brand hover:underline">{t("Export")}</a>
        {can("context.write") && <Button kind="quiet" onClick={() => setEditing(true)}>{t("Edit")}</Button>}
      </div>
    }>
      <p className="mb-4 max-w-[70ch] text-sm text-muted">{t("Every agent that works on this project receives the objective, the latest decisions and the files listed here.")}</p>
      <Load query={context}>
        {(c) => (
          <>
            <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
              <div><h3 className="text-sm text-muted">{t("Objective")}</h3><p dir="auto" className="mt-1 break-words">{c.objective || "–"}</p></div>
              {list(t("Decisions"), c.decisions)}{list(t("Blockers"), c.blockers)}{list(t("Files"), c.file_references)}
            </div>
            {c.history.length > 0 && (
              <details className="mt-6">
                <summary className="font-semibold">{t("History ({n})", { n: c.history.length })}</summary>
                <Table label={t("History ({n})", { n: c.history.length })} head={[t("Task"), t("Status"), t("Tests"), t("When")]}>
                  {[...c.history].reverse().map((h) => (
                    <tr key={h.run_id + h.at}><td><Link className="text-brand hover:underline" to={`/runs/${h.run_id}`}>{h.title}</Link></td><td><Status value={h.status} /></td><td>{h.tests ? i18n.label(h.tests) : "–"}</td><td className="text-muted">{i18n.dateTime(h.at)}</td></tr>
                  ))}
                </Table>
                {can("project.manage") && <Confirm title={t("Clear the history?")} body={t("Summaries of past runs are removed from the project context.")} action={t("Clear history")} onConfirm={() => clear.mutate({})} trigger={(open) => <Button kind="quiet" onClick={open}>{t("Clear history")}</Button>} />}
              </details>
            )}
            <Modal title={t("Edit context")} open={editing} onClose={() => setEditing(false)}>
              <form className="grid gap-4" onSubmit={(e) => {
                const v = readForm(e);
                save.mutate({ objective: v.objective, decisions: lines(v.decisions), blockers: lines(v.blockers), file_references: lines(v.files) }, { onSuccess: () => setEditing(false) });
              }}>
                <TextField label={t("Objective")} name="objective" multiline defaultValue={c.objective} />
                <TextField label={t("Decisions")} name="decisions" multiline defaultValue={c.decisions.join("\n")} hint={t("One per line")} />
                <TextField label={t("Blockers")} name="blockers" multiline defaultValue={c.blockers.join("\n")} hint={t("One per line")} />
                <TextField label={t("Files")} name="files" multiline ltr defaultValue={c.file_references.join("\n")} hint={t("One per line")} />
                <Problem error={save.error} />
                <Button type="submit" kind="primary" busy={save.isPending}>{t("Save")}</Button>
              </form>
            </Modal>
          </>
        )}
      </Load>
    </Section>
  );
}

export function ConnectionsPanel() {
  const { t } = useI18n();
  const { can } = useSession();
  const connections = useGet<Connection[]>("/repositories/connections");
  const [adding, setAdding] = useState(false);
  const connect = useSend("/repositories/connections");
  const [provider, setProvider] = useState("mock");
  const manage = can("repository.connect");
  return (
    <Section title={t("Repository connections")} aside={manage && <Button onClick={() => setAdding(true)}>{t("Connect")}</Button>}>
      <Load query={connections} empty={<Empty title={t("Nothing connected")}>{t("Use the demo repository to try the full workflow without a GitHub account.")}</Empty>}>
        {(rows) => <ul className="divide-y divide-line border-y border-line">{rows.map((c) => <ConnectionRow key={c.id} connection={c} manage={manage} />)}</ul>}
      </Load>
      <Modal title={t("Connect")} open={adding} onClose={() => setAdding(false)}>
        <form className="grid gap-4" onSubmit={(e) => {
          const v = readForm(e);
          connect.mutate({ provider, allow_push: !!v.push, ...(v.token ? { token: v.token } : {}) }, { onSuccess: () => setAdding(false) });
        }}>
          <SelectField label={t("Provider")} name="provider" value={provider} onChange={setProvider} options={[{ value: "mock", text: t("Demo repository (mock, on this server)") }, { value: "github", text: "GitHub" }]} />
          {provider === "github" && <TextField label={t("Fine-grained access token")} name="token" type="password" required ltr autoComplete="off" hint={t("Give it read access to contents, pull requests and checks. Add write access only if you want to publish. It is stored encrypted and never shown to agents.")} />}
          <Check label={t("Allow pushing new branches and opening pull requests")} name="push" hint={t("Even then, a person has to approve and publish every change.")} />
          <Problem error={connect.error} />
          <Button type="submit" kind="primary" busy={connect.isPending}>{t("Connect")}</Button>
        </form>
      </Modal>
    </Section>
  );
}

function ConnectionRow({ connection, manage }: { connection: Connection; manage: boolean }) {
  const { t } = useI18n();
  const path = `/repositories/connections/${connection.id}`;
  const update = useSend(path, "PATCH");
  const revoke = useSend(path, "DELETE");
  const add = useSend("/repositories");
  const webhook = useSend<unknown, { path: string; secret: string }>(`${path}/webhook`);
  const [browsing, setBrowsing] = useState(false);
  const active = connection.status === "connected";
  const available = useGet<{ full_name: string; private: boolean }[]>(browsing ? `${path}/available` : null);
  const added = useGet<Repository[]>("/repositories");
  const mine = added.data?.filter((r) => r.connection_id === connection.id) ?? [];
  return (
    <li className="py-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <span className="font-semibold">{connection.provider === "mock" ? t("Demo repository (mock, on this server)") : `GitHub · ${connection.account_login}`}</span>
          <span className="ms-3"><Status value={connection.status} /></span>
          <span className="block text-sm text-muted">{mine.length ? <Code>{mine.map((r) => r.full_name).join(", ")}</Code> : t("No repositories added")}</span>
        </div>
        {manage && active && (
          <div className="flex flex-wrap items-center gap-2">
            <Button onClick={() => setBrowsing(true)}>{t("Add repository")}</Button>
            {connection.provider === "github" && <Button onClick={() => webhook.mutate({})}>{t("Webhook secret")}</Button>}
            <Confirm title={t("Disconnect?")} body={t("The stored credential is destroyed. Projects keep their history but can no longer read the repository.")} action={t("Disconnect")} onConfirm={() => revoke.mutate({})} trigger={(open) => <Button kind="danger" onClick={open}>{t("Disconnect")}</Button>} />
          </div>
        )}
      </div>
      {manage && active && <div className="mt-3"><Check label={t("Allow pushing new branches and opening pull requests")} checked={connection.allow_push} onChange={(v) => update.mutate({ allow_push: v })} /></div>}
      <Problem error={update.error ?? revoke.error ?? webhook.error} />
      <Modal title={t("Add repository")} open={browsing} onClose={() => setBrowsing(false)}>
        <Load query={available} empty={<p className="text-muted">{t("This account can see no repositories.")}</p>}>
          {(rows) => (
            <ul className="divide-y divide-line">
              {rows.map((r) => (
                <li key={r.full_name} className="flex items-center justify-between gap-3 py-2"><Code>{r.full_name}</Code>
                  {mine.some((m) => m.full_name === r.full_name) ? <span className="text-sm text-ok">{t("Added")}</span> : <Button busy={add.isPending} onClick={() => add.mutate({ connection_id: connection.id, full_name: r.full_name })}>{t("Add")}</Button>}
                </li>
              ))}
            </ul>
          )}
        </Load>
        <Problem error={add.error} />
      </Modal>
      <Modal title={t("Webhook secret")} open={!!webhook.data} onClose={() => webhook.reset()}>
        <p className="mb-3 text-sm text-muted">{t("Copy it now. It is not shown again.")}</p>
        <p><Code>{location.origin}{webhook.data?.path}</Code></p><p className="mt-2"><Code>{webhook.data?.secret}</Code></p>
      </Modal>
    </li>
  );
}
