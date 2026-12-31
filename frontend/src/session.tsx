import { createContext, useContext, useState, type ReactNode } from "react";
import { setOrganization, useGet, type Me } from "./api";

interface Session { me: Me; organizationId: string; can: (permission: string) => boolean; switchTo: (id: string) => void }
const Context = createContext<Session | null>(null);

export function SessionProvider({ me, children }: { me: Me; children: ReactNode }) {
  const [chosen, choose] = useState(() => localStorage.getItem("wanger.organization") ?? "");
  const membership = me.memberships.find((m) => m.organization_id === chosen) ?? me.memberships[0];
  setOrganization(membership?.organization_id ?? "");
  const value: Session = {
    me,
    organizationId: membership?.organization_id ?? "",
    can: (permission) => membership?.permissions.includes(permission) ?? false,
    switchTo: (id) => {
      localStorage.setItem("wanger.organization", id);
      choose(id);
    },
  };
  // The key resets the state of every screen when the organization changes.
  return <Context.Provider value={value}><div key={value.organizationId} className="contents">{children}</div></Context.Provider>;
}

export function useSession() {
  const value = useContext(Context);
  if (!value) throw new Error("SessionProvider is missing");
  return value;
}
export const useMe = () => useGet<Me>("/auth/me");
