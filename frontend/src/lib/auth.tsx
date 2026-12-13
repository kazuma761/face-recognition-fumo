import { createContext, useCallback, useContext, useEffect, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api, setUnauthorizedHandler } from "./api";
import type { User } from "./types";

type AuthCtx = {
  user: User | null;
  loading: boolean;
  isAdmin: boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
};

const Ctx = createContext<AuthCtx | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const me = useQuery({
    queryKey: ["me"],
    queryFn: () => api.get<User>("/api/auth/me"),
    retry: false,
    staleTime: 60_000,
  });

  useEffect(() => {
    setUnauthorizedHandler(() => {
      qc.setQueryData(["me"], null);
      if (!location.pathname.startsWith("/login")) nav("/login", { replace: true, state: { from: location.pathname } });
    });
  }, [qc, nav]);

  const login = useCallback(async (email: string, password: string) => {
    const r = await api.post<{ user: User }>("/api/auth/login", { email, password });
    qc.clear();
    qc.setQueryData(["me"], (r as any).user ?? r);
    await qc.invalidateQueries({ queryKey: ["me"] });
  }, [qc]);

  const logout = useCallback(async () => {
    await api.post("/api/auth/logout").catch(() => undefined);
    qc.clear();
    qc.setQueryData(["me"], null);
    nav("/login", { replace: true });
  }, [qc, nav]);

  const user = (me.data as User | undefined) ?? null;
  return (
    <Ctx.Provider value={{ user, loading: me.isLoading, isAdmin: user?.role === "admin", login, logout }}>
      {children}
    </Ctx.Provider>
  );
}

export function useAuth() {
  const c = useContext(Ctx);
  if (!c) throw new Error("useAuth outside AuthProvider");
  return c;
}
