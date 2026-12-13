import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowLeft, Pencil, Power, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { api, type Page } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Camera, EventRow } from "@/lib/types";
import { fmtTime } from "@/lib/utils";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Confirm, Dialog, Skeleton, TBody, TD, TH, THead, TR, Table } from "@/components/ui";
import { DecisionBadge, EmptyState, PageHeader, Score, StateBadge, Thumb } from "@/components/common";
import { CameraTile } from "@/components/camera-tile";
import { CameraForm } from "@/components/camera-form";
import { RoiEditor } from "@/components/roi-editor";

type HealthSample = { ts: number; state: string; fps_in?: number; fps_proc?: number; frame_age_s?: number; dropped_pct?: number; reconnects?: number };

export function CameraDetailPage() {
  const { id } = useParams();
  const camId = Number(id);
  const { isAdmin } = useAuth();
  const nav = useNavigate();
  const qc = useQueryClient();
  const [editing, setEditing] = useState(false);
  const cam = useQuery({ queryKey: ["camera", camId], queryFn: () => api.get<Camera>(`/api/cameras/${camId}`), refetchInterval: 5000 });
  const health = useQuery({ queryKey: ["camera-health", camId], queryFn: () => api.get<HealthSample[]>(`/api/cameras/${camId}/health?minutes=60`), refetchInterval: 15000 });
  const events = useQuery({ queryKey: ["camera-events", camId], queryFn: () => api.get<Page<EventRow>>(`/api/events?camera_id=${camId}&page_size=15`), refetchInterval: 10000 });
  const c = cam.data;
  const patch = async (body: Record<string, unknown>) => {
    await api.patch(`/api/cameras/${camId}`, body);
    await qc.invalidateQueries({ queryKey: ["camera", camId] });
    await qc.invalidateQueries({ queryKey: ["cameras"] });
  };
  if (cam.isLoading) return <Skeleton className="aspect-video w-full" />;
  if (!c) return <EmptyState title="Camera not found" action={<Button asChild variant="outline"><Link to="/cameras">Back to cameras</Link></Button>} />;
  const h = c.health;
  const chart = (health.data ?? []).map((s) => ({ t: new Date(s.ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }), in: s.fps_in, out: s.fps_proc, dropped: s.dropped_pct }));
  return (
    <div className="space-y-4">
      <PageHeader
        title={c.name}
        description={`${c.location ?? "No location"} · direction ${c.direction} · ${c.main_url_masked}`}
        actions={
          <>
            <Button variant="ghost" asChild><Link to="/cameras"><ArrowLeft /> Cameras</Link></Button>
            {isAdmin && (
              <>
                <Dialog open={editing} onOpenChange={setEditing}>
                  <Button variant="outline" onClick={() => setEditing(true)}><Pencil /> Edit</Button>
                  {editing && <CameraForm camera={c} onDone={() => { setEditing(false); void qc.invalidateQueries({ queryKey: ["camera", camId] }); }} />}
                </Dialog>
                {c.enabled ? (
                  <Confirm
                    trigger={<Button variant="outline"><Power /> Disable</Button>}
                    title={`Disable ${c.name}?`}
                    description={`The engine stops processing ${c.name} and its live view stops. History stays.`}
                    confirmLabel="Disable"
                    onConfirm={async () => { await patch({ enabled: false }); toast.success(`${c.name} disabled`); }}
                  />
                ) : (
                  <Button variant="outline" onClick={async () => { await patch({ enabled: true }); toast.success(`${c.name} enabled`); }}><Power /> Enable</Button>
                )}
                <Confirm
                  trigger={<Button variant="destructive" disabled={(c.events ?? 0) > 0} title={(c.events ?? 0) > 0 ? "Cameras with events can only be disabled" : undefined}><Trash2 /> Delete</Button>}
                  title={`Delete ${c.name}?`}
                  description={`This removes ${c.name} and its relay paths. This cannot be undone.`}
                  onConfirm={async () => {
                    try {
                      await api.del(`/api/cameras/${camId}`);
                      toast.success(`${c.name} deleted`);
                      await qc.invalidateQueries({ queryKey: ["cameras"] });
                      nav("/cameras");
                    } catch (e: any) {
                      toast.error(e.message);
                    }
                  }}
                />
              </>
            )}
          </>
        }
      />
      <div className="grid gap-4 xl:grid-cols-[1fr_380px]">
        <CameraTile camera={c} main link={false} />
        <Card>
          <CardHeader><CardTitle>Health</CardTitle></CardHeader>
          <CardContent className="grid grid-cols-2 gap-3 text-sm">
            <div><p className="text-xs text-muted-foreground">State</p><StateBadge state={c.enabled ? h.state : "disabled"} /></div>
            <div><p className="text-xs text-muted-foreground">Resolution</p>{h.width ? `${h.width}×${h.height} ${h.codec ?? ""}` : "—"}</div>
            <div><p className="text-xs text-muted-foreground">fps decoded / processed</p>{h.fps_in != null ? `${h.fps_in.toFixed(1)} / ${(h.fps_proc ?? 0).toFixed(1)}` : "—"}{h.decode === "keyframes" && <span className="block text-[10px] text-muted-foreground">idle: keyframes only</span>}</div>
            <div><p className="text-xs text-muted-foreground">Newest frame age</p>{h.frame_age_s != null ? `${h.frame_age_s.toFixed(2)} s` : "—"}</div>
            <div><p className="text-xs text-muted-foreground">Reconnects</p>{h.reconnects ?? "—"}</div>
            <div><p className="text-xs text-muted-foreground">Dropped frames</p>{h.dropped_pct != null ? `${h.dropped_pct.toFixed(1)}%` : "—"}</div>
            <div><p className="text-xs text-muted-foreground">Decode errors</p>{h.decode_errors ?? "—"}</div>
            <div><p className="text-xs text-muted-foreground">Motion / tracks</p>{h.motion != null ? `${h.motion ? "active" : "idle"} / ${h.tracks ?? 0}` : "—"}</div>
            <div><p className="text-xs text-muted-foreground">Detector time</p>{h.detect_ms != null ? `${h.detect_ms.toFixed(0)} ms per frame` : "—"}</div>
            {h.error && <p className="col-span-2 text-xs text-destructive">{h.error}</p>}
            {!c.has_sub && <p className="col-span-2 text-xs text-warning">No sub-stream: the CPU profile decodes the main stream (higher CPU).</p>}
          </CardContent>
        </Card>
      </div>
      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader><CardTitle>Detection zone (ROI)</CardTitle></CardHeader>
          <CardContent><RoiEditor cameraId={camId} roi={c.roi} readOnly={!isAdmin} onSave={(roi) => patch(roi ? { roi } : { clear_roi: true })} /></CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Health, last hour</CardTitle></CardHeader>
          <CardContent className="h-64">
            {chart.length === 0 ? <p className="flex h-full items-center justify-center text-sm text-muted-foreground">No samples yet (the engine records one every 10 s).</p> : (
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={chart} margin={{ top: 8, right: 8, bottom: 0, left: -20 }}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="hsl(var(--border))" />
                  <XAxis dataKey="t" tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }} minTickGap={30} />
                  <YAxis tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }} />
                  <Tooltip contentStyle={{ background: "hsl(var(--popover))", border: "1px solid hsl(var(--border))", borderRadius: 6, fontSize: 12 }} />
                  <Line type="monotone" dataKey="in" name="fps in" stroke="hsl(var(--primary))" dot={false} strokeWidth={2} />
                  <Line type="monotone" dataKey="out" name="fps processed" stroke="hsl(var(--success))" dot={false} strokeWidth={2} />
                  <Line type="monotone" dataKey="dropped" name="dropped %" stroke="hsl(var(--destructive))" dot={false} strokeWidth={1} />
                </LineChart>
              </ResponsiveContainer>
            )}
          </CardContent>
        </Card>
      </div>
      <Card>
        <CardHeader><CardTitle>Recent passes</CardTitle></CardHeader>
        <Table>
          <THead><TR><TH>Snapshot</TH><TH>Who</TH><TH>Decision</TH><TH>Score</TH><TH>Time</TH><TH>Embeddings</TH></TR></THead>
          <TBody>
            {(events.data?.items ?? []).map((e) => (
              <TR key={e.id}>
                <TD><Thumb src={e.snapshot_url} alt="" className="h-10 w-10" /></TD>
                <TD>{e.employee_id ? <Link className="hover:underline" to={`/employees/${e.employee_id}`}>{e.employee_name}</Link> : <span className="text-destructive">Unknown</span>}</TD>
                <TD><DecisionBadge decision={e.decision} duplicate={e.is_duplicate} /></TD>
                <TD><Score value={e.score} /></TD>
                <TD className="tabular-nums">{fmtTime(e.decided_at)}</TD>
                <TD><Badge variant="secondary">{e.embeds_used}</Badge></TD>
              </TR>
            ))}
          </TBody>
        </Table>
        {events.data && events.data.items.length === 0 && <EmptyState title="No passes on this camera yet" />}
      </Card>
    </div>
  );
}
