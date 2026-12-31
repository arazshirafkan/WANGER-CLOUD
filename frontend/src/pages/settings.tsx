import { useState } from "react";
import { useGet, useSend, type Provider, type Resources } from "../api";
import { useI18n, type Locale } from "../i18n";
import { useSession } from "../session";
import { Button, Check, Code, Confirm, Load, Modal, PageHead, Problem, Section, SelectField, Status, Table, TextField, readForm } from "../ui";
import { ConnectionsPanel } from "./projects";

export function SettingsPage() {
  const { t } = useI18n();
  const { can } = useSession();
  return (
    <>
      <PageHead title={t("Settings")} />
      <ConnectionsPanel />
      <Providers />
      <Organization />
      <Limits />
      <Notifications />
      <Account />
      {can("audit.read") && <Audit />}
    </>
  );
}

function Account() {
  const { t, locale, setLocale } = useI18n();
  const { me } = useSession();
  const profile = useSend("/auth/me", "PATCH");
  const password = useSend("/auth/password");
  return (
    <Section title={t("Account")}>
      <div className="grid gap-10 lg:grid-cols-2">
        <form className="grid content-start gap-4" onSubmit={(e) => { const v = readForm(e); profile.mutate({ display_name: v.name, locale: v.locale }, { onSuccess: () => setLocale(v.locale as Locale) }); }}>
          <p className="text-sm text-muted"><Code>{me.user.email}</Code></p>
          <TextField label={t("Your name")} name="name" required defaultValue={me.user.display_name} />
          <SelectField key={locale} label={t("Language")} name="locale" defaultValue={locale} options={[{ value: "en", text: "English" }, { value: "fa", text: "فارسی" }]} />
          <Problem error={profile.error} />
          <Button type="submit" busy={profile.isPending} className="justify-self-start">{t("Save")}</Button>
        </form>
        <form className="grid content-start gap-4" onSubmit={(e) => { const form = e.currentTarget; const v = readForm(e); password.mutate({ current_password: v.old, new_password: v.new }, { onSuccess: () => form.reset() }); }}>
          <TextField label={t("Current password")} name="old" type="password" required ltr autoComplete="current-password" />
          <TextField label={t("New password")} name="new" type="password" required ltr minLength={12} autoComplete="new-password" hint={t("At least 12 characters. Your other sessions are signed out.")} />
          <Problem error={password.error} />
          {password.isSuccess && <p role="status" className="text-sm text-ok">{t("Password changed")}</p>}
          <Button type="submit" busy={password.isPending} className="justify-self-start">{t("Change password")}</Button>
        </form>
      </div>
    </Section>
  );
}

function Organization() {
  const { t, label } = useI18n();
  const { can, me } = useSession();
  const org = useGet<{ name: string; require_independent_approval: boolean }>("/organization");
  const members = useGet<{ user_id: string; display_name: string; email: string; role: string }[]>("/organization/members");
  const update = useSend("/organization", "PATCH");
  const role = useSend<{ id: string; role: string }>((b) => `/organization/members/${b.id}`, "PATCH");
  const remove = useSend<{ id: string }>((b) => `/organization/members/${b.id}`, "DELETE");
  const invite = useSend<unknown, { token: string; email: string }>("/organization/invitations");
  const [inviting, setInviting] = useState(false);
  const manage = can("member.manage");
  const roles = ["owner", "admin", "developer", "reviewer", "viewer"];
  return (
    <Section title={org.data ? t("People in {name}", { name: org.data.name }) : t("People")} aside={manage && <Button onClick={() => { invite.reset(); setInviting(true); }}>{t("Invite")}</Button>}>
      <Load query={members}>
        {(rows) => (
          <Table label={t("People")} head={[t("Name"), t("Email"), t("Role"), ""]}>
            {rows.map((m) => (
              <tr key={m.user_id}>
                <td className="font-medium">{m.display_name}</td><td><Code>{m.email}</Code></td>
                <td>{manage && m.user_id !== me.user.id ? (
                  <select aria-label={t("Role of {name}", { name: m.display_name })} value={m.role} onChange={(e) => role.mutate({ id: m.user_id, role: e.target.value })} className="rounded-md border border-line bg-ground px-2 py-1.5">
                    {roles.filter((r) => r !== "owner" || can("owner.manage")).map((r) => <option key={r} value={r}>{label(r)}</option>)}
                  </select>
                ) : label(m.role)}</td>
                <td className="text-end">{manage && m.user_id !== me.user.id && <Confirm title={t("Remove {name}?", { name: m.display_name })} body={t("They lose access to every project of this organization.")} action={t("Remove")} onConfirm={() => remove.mutate({ id: m.user_id })} trigger={(open) => <Button kind="quiet" className="text-bad" onClick={open}>{t("Remove")}</Button>} />}</td>
              </tr>
            ))}
          </Table>
        )}
      </Load>
      <div className="mt-4 grid gap-3">
        <Problem error={role.error ?? remove.error ?? update.error} />
        {can("org.manage") && org.data && <Check label={t("A task must be approved by someone other than its creator")} checked={org.data.require_independent_approval} onChange={(v) => update.mutate({ require_independent_approval: v })} />}
      </div>
      <Modal title={t("Invite")} open={inviting} onClose={() => setInviting(false)}>
        {invite.data ? (
          <div className="grid gap-3"><p>{t("Send this link to {email}. It works once, for seven days, and is not shown again.", { email: invite.data.email })}</p><p className="rounded-md bg-raised p-3"><Code>{`${location.origin}/join#${invite.data.token}`}</Code></p></div>
        ) : (
          <form className="grid gap-4" onSubmit={(e) => invite.mutate(readForm(e))}>
            <TextField label={t("Email")} name="email" type="email" required ltr />
            <SelectField label={t("Role")} name="role" defaultValue="developer" options={roles.slice(1).map((r) => ({ value: r, text: label(r) }))} />
            <Problem error={invite.error} />
            <Button type="submit" kind="primary" busy={invite.isPending}>{t("Create invitation link")}</Button>
          </form>
        )}
      </Modal>
    </Section>
  );
}

function Providers() {
  const { t, locale } = useI18n();
  const providers = useGet<Provider[]>("/providers");
  return (
    <Section title={t("Where workspaces run")}>
      <Load query={providers}>
        {(rows) => (
          <div className="divide-y divide-line border-y border-line">
            {rows.map((p) => (
              <details key={p.id} className="py-3">
                <summary className="font-semibold">{p.name} <span className="ms-3 font-normal"><Status value={p.status} /></span></summary>
                {p.blocked_reason && <p className="mt-2 text-sm text-warn" dir="ltr">{p.blocked_reason}</p>}
                {locale === "fa" && <p className="mt-2 text-[13px] text-muted">{t("These technical notes are available in English only.")}</p>}
                <dl dir="ltr" className="mt-3 grid gap-x-8 gap-y-3 text-start text-sm sm:grid-cols-2">
                  {([["Isolation", p.isolation], ["Authentication", p.authentication], ["Resource limits", p.resource_limits], ["Persistence", p.persistence], ["Network", p.network], ["Idle timeout", p.idle_timeout], ["Pricing", p.pricing], ["Free tier", p.free_tier], ["Security", p.security_notes]] as const).map(([k, v]) => <div key={k}><dt className="text-muted">{k}</dt><dd>{v}</dd></div>)}
                </dl>
              </details>
            ))}
          </div>
        )}
      </Load>
    </Section>
  );
}

function Limits() {
  const i18n = useI18n();
  const { t, number } = i18n;
  const resources = useGet<Resources>("/resources");
  return (
    <Section title={t("Limits and retention")}>
      <p className="mb-3 text-sm text-muted">{t("The operator sets these when starting the server.")}</p>
      <Load query={resources}>
        {({ limits: l, workspaces, executions }) => (
          <dl className="grid gap-x-10 text-sm sm:grid-cols-2">
            {([
              [t("Workspaces"), number(workspaces.limit)], [t("Executions at the same time"), number(executions.limit)],
              [t("Active tasks"), number(Number(l.max_queued_tasks))], [t("Longest command"), i18n.duration(Number(l.max_command_timeout) * 1000)],
              [t("Output per command"), i18n.bytes(Number(l.max_output_bytes))], [t("Idle workspaces stop after"), i18n.duration(Number(l.idle_stop_after_minutes) * 60_000)],
              [t("Logs and patches are kept for"), t("{n} days", { n: Number(l.log_retention_days) })], [t("Agents that may cost money"), l.allow_paid_providers ? t("Allowed") : t("Not allowed")],
              [t("Outbound network"), l.allow_workspace_egress ? t("Allowed") : t("Not allowed")],
            ] as [string, string][]).map(([k, v]) => <div key={k} className="flex justify-between gap-4 border-b border-line py-2"><dt className="text-muted">{k}</dt><dd className="font-medium">{v}</dd></div>)}
          </dl>
        )}
      </Load>
    </Section>
  );
}

function Notifications() {
  const i18n = useI18n();
  const { t } = i18n;
  const list = useGet<{ id: string; title: string; created_at: string; read_at: string | null; link: string }[]>("/notifications");
  const read = useSend("/notifications/read");
  return (
    <Section title={t("Notifications")} aside={!!list.data?.some((n) => !n.read_at) && <Button kind="quiet" onClick={() => read.mutate({})}>{t("Mark all as read")}</Button>}>
      <Load query={list} empty={<p className="text-muted">{t("No notifications.")}</p>}>
        {(rows) => <ul tabIndex={0} aria-label={t("Notifications")} className="max-h-72 overflow-y-auto border-y border-line text-sm">{rows.map((n) => <li key={n.id} className="flex justify-between gap-4 border-b border-line py-2 last:border-b-0"><a href={n.link} dir="auto" className={`min-w-0 hover:underline ${n.read_at ? "text-muted" : "font-medium"}`}>{n.title}</a><time className="flex-none text-muted">{i18n.ago(n.created_at)}</time></li>)}</ul>}
      </Load>
    </Section>
  );
}

function Audit() {
  const i18n = useI18n();
  const { t } = i18n;
  const audit = useGet<{ id: number; created_at: string; action: string; actor_id: string | null; target_type: string; target_id: string }[]>("/audit");
  const members = useGet<{ user_id: string; display_name: string }[]>("/organization/members");
  const name = (id: string | null) => (id ? (members.data?.find((m) => m.user_id === id)?.display_name ?? id.slice(0, 8)) : t("System"));
  return (
    <Section title={t("Audit log")}>
      <details><summary className="text-brand">{t("Show the last 100 entries")}</summary>
        <Load query={audit}>
          {(rows) => <Table label={t("Audit log")} head={[t("When"), t("Who"), t("Action"), t("Target")]}>{rows.map((a) => <tr key={a.id}><td className="whitespace-nowrap text-muted">{i18n.dateTime(a.created_at)}</td><td>{name(a.actor_id)}</td><td><Code>{a.action}</Code></td><td><Code>{a.target_type} {a.target_id.slice(0, 8)}</Code></td></tr>)}</Table>}
        </Load>
      </details>
    </Section>
  );
}
