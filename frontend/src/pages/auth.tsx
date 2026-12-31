import { useState } from "react";
import { useGet, useSend } from "../api";
import { useI18n } from "../i18n";
import { Button, Problem, TextField, readForm } from "../ui";

export function AuthPage() {
  const { t, locale, setLocale } = useI18n();
  // The invitation travels in the fragment, which browsers never send to a server.
  const [invitation] = useState(() => (location.pathname === "/join" ? location.hash.slice(1) : ""));
  const config = useGet<{ needs_first_account: boolean; open_registration: boolean }>("/auth/config");
  const [mode, setMode] = useState<"login" | "register" | null>(null);
  const register = mode ? mode === "register" : !!invitation || !!config.data?.needs_first_account;
  const send = useSend<Record<string, string>>(register ? "/auth/register" : "/auth/login");
  const canRegister = !!invitation || config.data?.needs_first_account || config.data?.open_registration;

  return (
    <div className="grid min-h-full lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <div className="flex flex-col justify-between gap-10 bg-side p-8 text-white lg:p-12">
        <p className="flex items-center gap-3 text-lg font-semibold"><img src="/icon.svg" alt="" className="size-8 rounded-md ring-1 ring-white/25" />Wanger Cloud</p>
        <div>
          <Relay />
          <p className="mt-8 max-w-[24ch] text-3xl leading-tight font-semibold text-balance">{t("When one agent runs out, the next one takes over.")}</p>
        </div>
        <p className="max-w-[46ch] text-sm">{t("Agents propose changes, tests decide, and nothing is published without a person.")}</p>
      </div>
      <main className="flex items-center justify-center p-8">
        <form className="grid w-full max-w-sm gap-5" onSubmit={(e) => send.mutate({ ...readForm(e), ...(register && invitation ? { invitation } : {}) })}>
          <h1 className="text-2xl font-semibold">{register ? (invitation ? t("Accept your invitation") : t("Create the first account")) : t("Sign in")}</h1>
          {register && <TextField label={t("Your name")} name="display_name" required maxLength={120} autoComplete="name" />}
          {register && !invitation && <TextField label={t("Organization name")} name="organization_name" required maxLength={120} autoComplete="organization" />}
          <TextField label={t("Email")} name="email" type="email" required ltr autoComplete="username" />
          <TextField label={t("Password")} name="password" type="password" required ltr minLength={register ? 12 : undefined}
            hint={register ? t("At least 12 characters") : undefined} autoComplete={register ? "new-password" : "current-password"} />
          <Problem error={send.error} />
          <Button type="submit" kind="primary" busy={send.isPending}>{register ? t("Create account") : t("Sign in")}</Button>
          <div className="flex justify-between">
            {canRegister && <Button kind="quiet" onClick={() => { send.reset(); setMode(register ? "login" : "register"); }}>{register ? t("I have an account") : t("Create account")}</Button>}
            <Button kind="quiet" lang={locale === "en" ? "fa" : "en"} onClick={() => setLocale(locale === "en" ? "fa" : "en")}>{locale === "en" ? "فارسی" : "English"}</Button>
          </div>
        </form>
      </main>
    </div>
  );
}

/** Two agent lines: the first ends, the second carries the task on. */
function Relay() {
  return (
    <svg viewBox="0 0 420 150" aria-hidden className="w-full max-w-md rtl:-scale-x-100">
      <path d="M8 40H190" stroke="#fff" strokeWidth="8" strokeLinecap="round" />
      <path d="M206 40H412" stroke="#fff" strokeOpacity=".28" strokeWidth="8" strokeLinecap="round" strokeDasharray="2 16" />
      <path d="M190 40C240 40 220 112 270 112H412" fill="none" stroke="#ffb866" strokeWidth="8" strokeLinecap="round" />
      {[8, 98].map((x) => <circle key={x} cx={x + 4} cy="40" r="11" fill="#1d3fae" stroke="#fff" strokeWidth="6" />)}
      <rect x="180" y="30" width="20" height="20" transform="rotate(45 190 40)" fill="#ffb866" />
      {[290, 352].map((x) => <circle key={x} cx={x} cy="112" r="11" fill="#1d3fae" stroke="#ffb866" strokeWidth="6" />)}
      <circle cx="406" cy="112" r="12" fill="#ffb866" />
    </svg>
  );
}
