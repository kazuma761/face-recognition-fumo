import { useQuery } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AlarmClock, Camera as CamIcon, Cpu, HelpCircle, UserCheck } from "lucide-react";
import { api } from "@/lib/api";
import { useLive } from "@/lib/live";
import type { Camera } from "@/lib/types";
import { Card, CardContent, CardHeader, CardTitle, Skeleton } from "@/components/ui";
import { StatCard } from "@/components/common";
import { CameraGrid } from "@/components/camera-grid";
import { LiveFeed } from "@/components/live-feed";

type Summary = {
  date: string; active_employees: number; present: number; late: number; unknown_today: number;
  arrivals_15min: { t: string; count: number }[]; passes_15min: { t: string; known: number; unknown: number }[];
};

export function OverviewPage() {
  const { status } = useLive();
  const summary = useQuery({ queryKey: ["summary"], queryFn: () => api.get<Summary>("/api/attendance/today/summary"), refetchInterval: 30_000 });
  const cams = useQuery({ queryKey: ["cameras"], queryFn: () => api.get<{ items: Camera[] }>("/api/cameras"), refetchInterval: 10_000 });
  const s = summary.data;
  const online = status && status.online !== false;
  const total = (cams.data?.items ?? []).filter((c) => c.enabled).length;
  const live = online ? status!.cameras_live : 0;
  const load = online
    ? status!.device === "gpu" && status!.gpu
      ? `GPU ${status!.gpu.util_pct}% · CPU ${status!.cpu_cores_used ?? "–"} cores`
      : `${status!.cpu_cores_used ?? "–"} CPU cores · queue ${status!.queue_depth}`
    : "not running";
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <StatCard label="Present today" icon={<UserCheck />} loading={summary.isLoading} value={s ? `${s.present}` : "–"} sub={s ? `of ${s.active_employees} active employees` : undefined} />
        <StatCard label="Late today" icon={<AlarmClock />} loading={summary.isLoading} value={s?.late ?? "–"} tone={s && s.late > 0 ? "warning" : undefined} />
        <StatCard label="Unknown faces today" icon={<HelpCircle />} loading={summary.isLoading} value={s?.unknown_today ?? "–"} />
        <StatCard label="Cameras live" icon={<CamIcon />} loading={cams.isLoading} value={`${live} / ${total}`} tone={total > 0 && live < total ? "warning" : undefined} />
        <StatCard label="Engine" icon={<Cpu />} value={online ? (status!.device ?? "engine").toUpperCase() : "Offline"} sub={load} tone={online ? undefined : "danger"} />
      </div>
      <div className="grid gap-4 xl:grid-cols-[1fr_340px]">
        <div className="min-w-0">
          {cams.isLoading ? <Skeleton className="aspect-video w-full" /> : <CameraGrid cameras={(cams.data?.items ?? []).filter((c) => c.enabled)} />}
        </div>
        <div className="h-[560px] xl:h-auto xl:max-h-[calc(100vh-220px)]">
          <LiveFeed />
        </div>
      </div>
      <Card>
        <CardHeader>
          <CardTitle>Arrivals per 15 minutes, today</CardTitle>
        </CardHeader>
        <CardContent className="h-56">
          {summary.isLoading ? <Skeleton className="h-full w-full" /> : (s?.arrivals_15min.length ?? 0) === 0 ? (
            <p className="flex h-full items-center justify-center text-sm text-muted-foreground">No arrivals recorded yet today.</p>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={s!.arrivals_15min} margin={{ top: 8, right: 8, bottom: 0, left: -20 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="hsl(var(--border))" />
                <XAxis dataKey="t" tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }} />
                <Tooltip contentStyle={{ background: "hsl(var(--popover))", border: "1px solid hsl(var(--border))", borderRadius: 6, fontSize: 12 }} />
                <Bar dataKey="count" name="Arrivals" fill="hsl(var(--primary))" radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
