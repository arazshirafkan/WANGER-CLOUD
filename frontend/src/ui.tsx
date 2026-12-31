import { useEffect, useId, useRef, useState, type ButtonHTMLAttributes, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import type { ApiError } from "./api";
import { useI18n } from "./i18n";

const TONES: Record<string, string> = {
  ok: "text-ok",
  warn: "text-warn",
  bad: "text-bad",
  live: "text-brand",
  idle: "text-muted",
};
const STATUS: Record<string, [tone: string, shape: string]> = {
  SUCCEEDED: ["ok", "●"], HEALTHY: ["ok", "●"], connected: ["ok", "●"], available: ["ok", "●"], APPROVED: ["ok", "●"],
  passed: ["ok", "●"], READY: ["ok", "●"],
  RUNNING: ["live", "◐"], QUEUED: ["live", "○"], CREATING: ["live", "◐"], STOPPING: ["live", "◐"], DELETING: ["live", "◐"],
  WAITING_FOR_AGENT: ["warn", "◆"], WAITING_FOR_APPROVAL: ["warn", "◆"], PENDING: ["idle", "○"], EXHAUSTED: ["warn", "◆"],
  UNKNOWN: ["idle", "○"], FAILED: ["bad", "■"], TIMED_OUT: ["bad", "■"], BLOCKED: ["bad", "■"], blocked: ["idle", "■"],
  UNHEALTHY: ["bad", "■"], REJECTED: ["bad", "■"], failed: ["bad", "■"],
};

/** Shape and text carry the meaning; colour only supports it. */
export function Status({ value }: { value: string }) {
  const { label } = useI18n();
  const [tone, shape] = STATUS[value] ?? ["idle", "○"];
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap text-sm font-medium ${TONES[tone!]}`}>
      <span aria-hidden className="text-[10px]">{shape}</span>
      {label(value)}
    </span>
  );
}

const BUTTON = {
  primary: "bg-brand-fill text-white hover:brightness-110",
  plain: "border border-line bg-ground hover:bg-raised",
  danger: "border border-bad text-bad hover:bg-raised",
  quiet: "text-brand hover:underline",
};
export function Button({
  kind = "plain", busy, className = "", children, ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { kind?: keyof typeof BUTTON; busy?: boolean }) {
  return (
    <button
      type="button"
      {...rest}
      disabled={rest.disabled || busy}
      aria-busy={busy || undefined}
      className={`inline-flex min-h-10 items-center justify-center gap-2 rounded-md text-sm font-semibold disabled:opacity-50 ${kind === "quiet" ? "" : "px-4"} ${BUTTON[kind]} ${className}`}
    >
      {children}
    </button>
  );
}

export function PageHead({ title, meta, actions, back }: { title: ReactNode; meta?: ReactNode; actions?: ReactNode; back?: { to: string; text: string } }) {
  return (
    <header className="mb-7 flex flex-wrap items-end justify-between gap-x-6 gap-y-4">
      <div className="min-w-0">
        {back && <Link to={back.to} className="text-sm text-brand hover:underline">{back.text}</Link>}
        <h1 className="text-[28px] leading-tight font-semibold tracking-tight break-words">{title}</h1>
        {meta && <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-muted">{meta}</div>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </header>
  );
}

export function Section({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="mb-10 min-w-0">
      <div className="mb-3 flex items-center justify-between gap-4">
        <h2 id={id} className="text-lg font-semibold">{title}</h2>
        {aside}
      </div>
      {children}
    </section>
  );
}

export function Problem({ error }: { error: ApiError | null | undefined }) {
  const i18n = useI18n();
  if (!error) return null;
  return <p role="alert" className="rounded-md border border-bad px-3 py-2 text-sm text-bad">{i18n.error(error)}</p>;
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed border-line px-6 py-10 text-center">
      <p className="font-semibold">{title}</p>
      {children && <div className="mx-auto mt-2 max-w-[52ch] text-sm text-muted">{children}</div>}
    </div>
  );
}

/** Loading, error, empty and content states in one place, so no page can forget one. */
export function Load<T>({ query, empty, children }: {
  query: { data: T | undefined; error: ApiError | null; refetch: () => unknown };
  empty?: ReactNode;
  children: (data: T) => ReactNode;
}) {
  const { t } = useI18n();
  if (query.data !== undefined) {
    if (empty && Array.isArray(query.data) && query.data.length === 0) return <>{empty}</>;
    return <>{children(query.data)}</>;
  }
  if (query.error)
    return (
      <div className="flex flex-col items-start gap-3">
        <Problem error={query.error} />
        <Button onClick={() => query.refetch()}>{t("Try again")}</Button>
      </div>
    );
  return (
    <div role="status" aria-label={t("Loading")} className="grid gap-2">
      {[0, 1, 2].map((i) => <div key={i} className="h-11 rounded-md bg-raised" />)}
    </div>
  );
}

export function Table({ label, head, children }: { label: string; head: string[]; children: ReactNode }) {
  const { t } = useI18n();
  return (
    <div className="relative overflow-x-auto border-t border-line" tabIndex={0} role="region" aria-label={label}>
      <table className="w-full border-collapse text-sm [&_td]:border-b [&_td]:border-line [&_td]:py-2.5 [&_td]:pe-5 [&_td]:align-top [&_tr:last-child_td]:border-b-0">
        <thead>
          <tr>
            {head.map((h, i) => (
              <th key={i} scope="col" className="border-b border-line py-2 pe-5 text-start font-medium whitespace-nowrap text-muted">{h || <span className="sr-only">{t("Actions")}</span>}</th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: (id: string, describedBy?: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="grid gap-1.5">
      <label htmlFor={id} className="text-sm font-medium">{label}</label>
      {children(id, hint ? `${id}-hint` : undefined)}
      {hint && <p id={`${id}-hint`} className="text-[13px] text-muted">{hint}</p>}
    </div>
  );
}

export function TextField({ label, hint, name, multiline, ltr, ...rest }: {
  label: string; hint?: ReactNode; name: string; multiline?: boolean; ltr?: boolean; type?: string; defaultValue?: string;
  required?: boolean; minLength?: number; maxLength?: number; autoComplete?: string; placeholder?: string; readOnly?: boolean;
}) {
  const className = `field ${ltr ? "code" : ""}`;
  return (
    <Field label={label} hint={hint}>
      {(id, describedBy) =>
        multiline ? (
          <textarea id={id} name={name} rows={4} aria-describedby={describedBy} className={className} dir={ltr ? "ltr" : "auto"} {...rest} />
        ) : (
          <input id={id} name={name} aria-describedby={describedBy} className={className} dir={ltr ? "ltr" : "auto"} {...rest} />
        )
      }
    </Field>
  );
}

export function SelectField({ label, hint, name, options, ...rest }: {
  label: string; hint?: ReactNode; name: string; options: { value: string; text: string; disabled?: boolean }[];
  defaultValue?: string; value?: string; onChange?: (value: string) => void; required?: boolean;
}) {
  const { onChange, ...props } = rest;
  return (
    <Field label={label} hint={hint}>
      {(id, describedBy) => (
        <select id={id} name={name} aria-describedby={describedBy} className="field" {...props} onChange={onChange && ((e) => onChange(e.target.value))}>
          {options.map((o) => <option key={o.value} value={o.value} disabled={o.disabled}>{o.text}</option>)}
        </select>
      )}
    </Field>
  );
}

export function Check({ label, hint, name, defaultChecked, checked, onChange, required }: {
  label: string; hint?: string; name?: string; defaultChecked?: boolean; checked?: boolean; onChange?: (v: boolean) => void; required?: boolean;
}) {
  return (
    <label className="flex items-start gap-3 text-sm">
      <input type="checkbox" name={name} defaultChecked={defaultChecked} checked={checked} required={required}
        onChange={onChange && ((e) => onChange(e.target.checked))} className="mt-0.5 size-4.5 flex-none accent-(--color-brand-fill)" />
      <span>
        <span className="font-medium">{label}</span>
        {hint && <span className="block text-[13px] text-muted">{hint}</span>}
      </span>
    </label>
  );
}

export type FormValues = Record<string, string> & { get?: never };
export function readForm(event: FormEvent<HTMLFormElement>): Record<string, string> {
  event.preventDefault();
  return Object.fromEntries([...new FormData(event.currentTarget)].map(([k, v]) => [k, String(v)]));
}

export function Modal({ title, open, onClose, children }: { title: string; open: boolean; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const { t } = useI18n();
  useEffect(() => {
    const dialog = ref.current;
    if (open && dialog && !dialog.open) dialog.showModal();
  }, [open]);
  if (!open) return null;
  return (
    <dialog ref={ref} aria-labelledby={id} onClose={onClose} className="m-auto max-h-[90dvh] w-[min(560px,calc(100vw-32px))] overflow-y-auto rounded-xl border border-line bg-ground p-6">
      <div className="mb-5 flex items-start justify-between gap-4">
        <h2 id={id} className="text-xl font-semibold">{title}</h2>
        <button type="button" onClick={onClose} aria-label={t("Close")} className="-m-2 size-10 flex-none text-xl text-muted hover:text-ink">×</button>
      </div>
      {children}
    </dialog>
  );
}

/** Destructive actions always go through this. */
export function Confirm({ trigger, title, body, action, onConfirm, busy }: {
  trigger: (open: () => void) => ReactNode; title: string; body: string; action: string; onConfirm: () => void; busy?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const { t } = useI18n();
  return (
    <>
      {trigger(() => setOpen(true))}
      <Modal title={title} open={open} onClose={() => setOpen(false)}>
        <p className="text-muted">{body}</p>
        <div className="mt-6 flex justify-end gap-2">
          <Button onClick={() => setOpen(false)}>{t("Keep it")}</Button>
          <Button kind="danger" busy={busy} onClick={() => { onConfirm(); setOpen(false); }}>{action}</Button>
        </div>
      </Modal>
    </>
  );
}

export function Facts({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-x-8 gap-y-4 border-y border-line py-4">
      {items.map(([term, value]) => (
        <div key={term} className="min-w-0">
          <dt className="text-[13px] text-muted">{term}</dt>
          <dd className="mt-0.5 font-medium break-words">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export const Code = ({ children }: { children: ReactNode }) => <bdi dir="ltr" className="code break-all">{children}</bdi>;
