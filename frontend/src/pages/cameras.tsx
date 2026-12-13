import { useQuery } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Camera as CamIcon, Plus } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Camera } from "@/lib/types";
import { Badge, Button, Card, Dialog, TBody, TD, TH, THead, TR, Table } from "@/components/ui";
import { EmptyState, PageHeader, SearchBox, SkeletonRows, StateBadge } from "@/components/common";
import { CameraForm } from "@/components/camera-form";

export function CamerasPage() {
  const { isAdmin } = useAuth();
  const nav = useNavigate();
  const [sp, setSp] = useSearchParams();
  const q = sp.get("q") ?? "";
  const adding = sp.get("add") === "1";
  const cams = useQuery({ queryKey: ["cameras", q], queryFn: () => api.get<{ items: Camera[] }>(`/api/cameras${q ? `?q=${encodeURIComponent(q)}` : ""}`), refetchInterval: 5000 });
  const setAdd = (v: boolean) => {
    const n = new URLSearchParams(sp);
    if (v) n.set("add", "1"); else n.delete("add");
    setSp(n, { replace: true });
  };
  const items = cams.data?.items ?? [];
  return (
    <div>
      <PageHeader
        title="Cameras"
        description="Each camera is pulled once by MediaMTX; the engine and browsers read the relay."
        actions={isAdmin && (
          <Dialog open={adding} onOpenChange={setAdd}>
            <Button onClick={() => setAdd(true)}><Plus /> Add camera</Button>
            {adding && <CameraForm onDone={(c) => { setAdd(false); nav(`/cameras/${c.id}`); }} />}
          </Dialog>
        )}
      />
      <Card>
        <div className="flex items-center gap-2 border-b p-3">
          <SearchBox value={q} onChange={(v) => setSp(v ? { q: v } : {}, { replace: true })} placeholder="Search name or location" />
        </div>
        <Table>
          <THead>
            <TR>
              <TH>Name</TH><TH>Location</TH><TH>Direction</TH><TH>State</TH><TH className="text-right" title="Frames decoded / processed per second. While idle only keyframes are decoded.">fps in / out</TH>
              <TH className="text-right">Last frame</TH><TH className="text-right">Reconnects</TH><TH className="text-right">Dropped</TH>
            </TR>
          </THead>
          <TBody>
            {cams.isLoading ? <SkeletonRows cols={8} rows={4} /> : items.map((c) => (
              <TR key={c.id} className="cursor-pointer" onClick={() => nav(`/cameras/${c.id}`)}>
                <TD className="font-medium">{c.name}{!c.has_sub && <Badge variant="warning" className="ml-2">no sub-stream</Badge>}</TD>
                <TD className="text-muted-foreground">{c.location ?? "—"}</TD>
                <TD><Badge variant="outline">{c.direction}</Badge></TD>
                <TD><StateBadge state={c.enabled ? c.health.state : "disabled"} /></TD>
                <TD className="text-right tabular-nums">{c.health.fps_in != null ? `${c.health.fps_in.toFixed(1)} / ${(c.health.fps_proc ?? 0).toFixed(1)}` : "—"}</TD>
                <TD className="text-right tabular-nums">{c.health.frame_age_s != null ? `${c.health.frame_age_s.toFixed(1)} s` : "—"}</TD>
                <TD className="text-right tabular-nums">{c.health.reconnects ?? "—"}</TD>
                <TD className="text-right tabular-nums">{c.health.dropped_pct != null ? `${c.health.dropped_pct.toFixed(1)}%` : "—"}</TD>
              </TR>
            ))}
          </TBody>
        </Table>
        {!cams.isLoading && items.length === 0 && (
          <EmptyState icon={<CamIcon />} title={q ? "No cameras match" : "No cameras yet"} hint={q ? "Try another search." : "Add a camera: give its RTSP URL, test the connection, then save."} action={isAdmin && !q ? <Button size="sm" onClick={() => setAdd(true)}><Plus /> Add camera</Button> : undefined} />
        )}
      </Card>
    </div>
  );
}
