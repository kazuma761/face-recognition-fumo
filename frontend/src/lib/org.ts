import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import type { Department, Shift } from "./types";

const asList = <T,>(d: any): T[] => (Array.isArray(d) ? d : d?.items ?? []);

export function useDepartments() {
  return useQuery({ queryKey: ["departments"], queryFn: async () => asList<Department>(await api.get("/api/departments")), staleTime: 60_000 });
}

export function useShifts() {
  return useQuery({ queryKey: ["shifts"], queryFn: async () => asList<Shift>(await api.get("/api/shifts")), staleTime: 60_000 });
}
