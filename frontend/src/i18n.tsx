import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import type { ApiError } from "./api";
import { errors, fa, type Text } from "./fa";

export type Locale = "en" | "fa";
type Vars = Record<string, string | number>;

function build(locale: Locale) {
  const tag = locale === "fa" ? "fa-IR" : "en-GB";
  const number = new Intl.NumberFormat(tag, { maximumFractionDigits: 1 });
  const dateTime = new Intl.DateTimeFormat(tag, { dateStyle: "medium", timeStyle: "short" });
  const time = new Intl.DateTimeFormat(tag, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const day = new Intl.DateTimeFormat(tag, { day: "numeric", month: "short", timeZone: "UTC" });
  const relative = new Intl.RelativeTimeFormat(tag, { numeric: "auto" });
  const unit = (value: number, name: string) =>
    new Intl.NumberFormat(tag, { style: "unit", unit: name, unitDisplay: "short", maximumFractionDigits: 1 }).format(value);

  const t = (text: Text, vars?: Vars) => {
    let out: string = locale === "fa" ? fa[text] : text;
    for (const [key, value] of Object.entries(vars ?? {}))
      out = out.replaceAll(`{${key}}`, typeof value === "number" ? number.format(value) : value);
    return out;
  };
  return {
    locale,
    dir: locale === "fa" ? ("rtl" as const) : ("ltr" as const),
    arrow: locale === "fa" ? " ← " : " → ",
    t,
    /** Labels for values that come from the API. Values without a translation stay in English. */
    label: (value: string) => {
      const text = value.charAt(0).toUpperCase() + value.slice(1).toLowerCase().replace(/[_.]/g, " ");
      return text in fa ? t(text as Text) : text;
    },
    number: (value: number) => number.format(value),
    dateTime: (value: string) => dateTime.format(new Date(value)),
    time: (value: string) => time.format(new Date(value)),
    day: (value: string) => day.format(new Date(value)),
    ago: (value: string) => {
      const seconds = (new Date(value).getTime() - Date.now()) / 1000;
      for (const [name, size] of [["day", 86400], ["hour", 3600], ["minute", 60]] as const)
        if (Math.abs(seconds) >= size) return relative.format(Math.round(seconds / size), name);
      return relative.format(0, "second");
    },
    duration: (ms: number) =>
      ms < 1000 ? unit(ms, "millisecond") : ms < 60_000 ? unit(ms / 1000, "second") : ms < 3_600_000 ? unit(ms / 60_000, "minute") : unit(ms / 3_600_000, "hour"),
    bytes: (value: number) =>
      value < 1024 ? unit(value, "byte") : value < 1024 ** 2 ? unit(value / 1024, "kilobyte") : value < 1024 ** 3 ? unit(value / 1024 ** 2, "megabyte") : unit(value / 1024 ** 3, "gigabyte"),
    money: (value: number) => new Intl.NumberFormat(tag, { style: "currency", currency: "USD", maximumFractionDigits: 4 }).format(value),
    error: (error: ApiError) => {
      if (error.code === "validation_failed" && error.fields.length)
        return `${t("Some fields are not valid")}: ${error.fields.map((f) => `${f.field} (${f.reason})`).join(", ")}`;
      const known = errors[error.code];
      if (error.code === "network") return known![locale];
      return locale === "fa" ? (known?.fa ?? (error.message || t("Something went wrong"))) : error.message || t("Something went wrong");
    },
  };
}

type I18n = ReturnType<typeof build> & { setLocale: (locale: Locale) => void };
const Context = createContext<I18n | null>(null);
const STORAGE = "wanger.locale";
/** A language picked in this browser wins over the one saved in the account. */
export const hasLocalChoice = () => localStorage.getItem(STORAGE) !== null;

export function I18nProvider({ children, initial }: { children: ReactNode; initial?: Locale }) {
  const [locale, set] = useState<Locale>(() => initial ?? (localStorage.getItem(STORAGE) === "fa" ? "fa" : "en"));
  const setLocale = useCallback((next: Locale) => {
    localStorage.setItem(STORAGE, next);
    set(next);
  }, []);
  const value = useMemo(() => ({ ...build(locale), setLocale }), [locale, setLocale]);
  useEffect(() => {
    document.documentElement.lang = locale;
    document.documentElement.dir = value.dir;
  }, [locale, value.dir]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useI18n() {
  const value = useContext(Context);
  if (!value) throw new Error("I18nProvider is missing");
  return value;
}
