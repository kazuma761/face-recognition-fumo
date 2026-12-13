import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Radio } from "lucide-react";
import { api, type Page } from "@/lib/api";
import { useChannel } from "@/lib/live";
import type { EventRow, FeedMsg } from "@/lib/types";
import { fmtTime } from "@/lib/utils";
import { Card, CardContent, CardHeader, CardTitle, Skeleton } from "./ui";
import { EmptyState, Thumb } from "./common";

type Item = { id: number; name: string | null; code?: string | null; decision: string; camera?: string | null; at: string; score?: number | null; snapshot?: string | null };

const fromEvent = (e: EventRow): Item => ({ id: e.id, name: e.employee_name ?? null, code: e.employee_code, decision: e.decision, camera: e.camera, at: e.decided_at, score: e.score, snapshot: e.snapshot_url });
const fromFeed = (m: FeedMsg): Item => ({ id: m.event_id, name: m.employee_name ?? null, code: m.employee_code, decision: m.decision, camera: m.camera, at: m.decided_at, score: m.score, snapshot: m.snapshot_url });

export function LiveFeed({ limit = 50, cameraId }: { limit?: number; cameraId?: number }) {
  const nav = useNavigate();
  const initial = useQuery({
    queryKey: ["feed-initial", cameraId ?? null],
    queryFn: () => api.get<Page<EventRow>>(`/api/events?limit=${limit}&include_duplicates=false${cameraId ? `&camera_id=${cameraId}` : ""}`),
  });
  const [items, setItems] = useState<Item[]>([]);
  useEffect(() => {
    if (!initial.data) return;
    setItems((cur) => {
      const ids = new Set(initial.data.items.map((e) => e.id));
      const extra = cur.filter((i) => !ids.has(i.id));
      return [...extra, ...initial.data.items.map(fromEvent)].sort((a, b) => b.id - a.id).slice(0, limit);
    });
  }, [initial.data, limit]);
  useChannel<FeedMsg>("feed", (m) => {
    if (cameraId && m.camera_id !== cameraId) return;
    setItems((cur) => (cur.some((i) => i.id === m.event_id) ? cur : [fromFeed(m), ...cur].slice(0, limit)));
  });
  return (
    <Card className="flex h-full flex-col">
      <CardHeader className="flex-row items-center justify-between space-y-0">
        <CardTitle className="flex items-center gap-2"><Radio className="h-4 w-4 text-success" />Live recognition</CardTitle>
      </CardHeader>
      <CardContent className="min-h-0 flex-1 overflow-y-auto p-2" data-testid="live-feed">
        {initial.isLoading ? (
          <div className="space-y-2">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-12 w-full" />)}</div>
        ) : items.length === 0 ? (
          <EmptyState title="No passes yet" hint="Recognised and unknown passes appear here as they happen." />
        ) : (
          <ul className="space-y-1">
            {items.map((i) => (
              <li key={i.id}>
                <button onClick={() => nav(`/events?id=${i.id}`)} className="flex w-full items-center gap-3 rounded-md p-1.5 text-left hover:bg-accent">
                  <Thumb src={i.snapshot} alt="" className="h-11 w-11 shrink-0" />
                  <div className="min-w-0 flex-1">
                    <p className={i.decision === "recognized" ? "truncate text-sm font-medium" : "truncate text-sm font-medium text-destructive"}>
                      {i.decision === "recognized" ? i.name ?? i.code : "Unknown"}
                    </p>
                    <p className="truncate text-xs text-muted-foreground">{i.camera} · {fmtTime(i.at)}</p>
                  </div>
                  <span className="text-xs tabular-nums text-muted-foreground">{i.score != null ? i.score.toFixed(2) : ""}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
