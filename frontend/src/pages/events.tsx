import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ListChecks } from "lucide-react";
import { api, qs, type Page } from "@/lib/api";
import type { Camera, EventRow } from "@/lib/types";
import { fmtDateTime } from "@/lib/utils";
import { Badge, Card, Dialog, DialogContent, Input, NativeSelect, TBody, TD, TH, THead, TR, Table } from "@/components/ui";
import { DecisionBadge, EmptyState, PageHeader, Pager, Score, SkeletonRows, SortTH, Thumb, useTableParams } from "@/components/common";

export function EventsPage() {
  const t = useTableParams({ sort: "decided_at", order: "desc" });
  const cams = useQuery({ queryKey: ["cameras"], queryFn: () => api.get<{ items: Camera[] }>("/api/cameras") });
  const openId = t.get("id");
  const params = {
    page: t.page, page_size: t.pageSize, sort: t.sort, order: t.order, camera_id: t.get("camera_id"), decision: t.get("decision"),
    employee_id: t.get("employee_id"), since: t.get("since") ? new Date(t.get("since")).toISOString() : "", until: t.get("until") ? new Date(t.get("until")).toISOString() : "",
  };
  const list = useQuery({ queryKey: ["events", params], queryFn: () => api.get<Page<EventRow>>(`/api/events${qs(params)}`), placeholderData: (p) => p, refetchInterval: 15000 });
  const one = useQuery({ queryKey: ["event", openId], queryFn: () => api.get<EventRow>(`/api/events/${openId}`), enabled: !!openId });
  const items = list.data?.items ?? [];
  return (
    <div>
      <PageHeader title="Events" description="Every decided pass: recognised or unknown, with its snapshot." />
      <Card>
        <div className="flex flex-wrap items-center gap-2 border-b p-3">
          <NativeSelect className="w-auto" value={params.camera_id} onChange={(e) => t.set({ camera_id: e.target.value })} aria-label="Camera">
            <option value="">All cameras</option>
            {(cams.data?.items ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </NativeSelect>
          <NativeSelect className="w-auto" value={params.decision} onChange={(e) => t.set({ decision: e.target.value })} aria-label="Decision">
            <option value="">All decisions</option><option value="recognized">Recognised</option><option value="unknown">Unknown</option>
          </NativeSelect>
          <Input type="datetime-local" className="w-auto" value={t.get("since")} onChange={(e) => t.set({ since: e.target.value })} aria-label="Since" />
          <span className="text-muted-foreground">to</span>
          <Input type="datetime-local" className="w-auto" value={t.get("until")} onChange={(e) => t.set({ until: e.target.value })} aria-label="Until" />
          {params.employee_id && <Badge variant="secondary" className="cursor-pointer" onClick={() => t.set({ employee_id: "" })}>employee filter ✕</Badge>}
        </div>
        <Table>
          <THead>
            <TR>
              <TH>Snapshot</TH><TH>Who</TH><TH>Camera</TH>
              <SortTH col="decided_at" label="Time" sort={t.sort} order={t.order} onSort={(s, o) => t.set({ sort: s, order: o })} />
              <SortTH col="score" label="Score" sort={t.sort} order={t.order} onSort={(s, o) => t.set({ sort: s, order: o })} />
              <TH>Decision</TH><TH className="text-right">Embeddings</TH><TH className="text-right">Time to ID</TH>
            </TR>
          </THead>
          <TBody>
            {list.isLoading ? <SkeletonRows cols={8} /> : items.map((e) => (
              <TR key={e.id} className="cursor-pointer" onClick={() => t.set({ id: e.id }, false)}>
                <TD><Thumb src={e.snapshot_url} alt="" className="h-10 w-10" /></TD>
                <TD>{e.employee_id ? <Link onClick={(ev) => ev.stopPropagation()} className="hover:underline" to={`/employees/${e.employee_id}`}>{e.employee_name}</Link> : <span className="text-destructive">Unknown</span>}</TD>
                <TD className="text-muted-foreground">{e.camera}</TD>
                <TD className="whitespace-nowrap tabular-nums">{fmtDateTime(e.decided_at)}</TD>
                <TD><Score value={e.score} /></TD>
                <TD><DecisionBadge decision={e.decision} duplicate={e.is_duplicate} /></TD>
                <TD className="text-right tabular-nums">{e.embeds_used}</TD>
                <TD className="text-right tabular-nums">{e.time_to_id_s != null ? `${e.time_to_id_s.toFixed(2)} s` : "—"}</TD>
              </TR>
            ))}
          </TBody>
        </Table>
        {!list.isLoading && items.length === 0 && <EmptyState icon={<ListChecks />} title="No events" hint="Passes appear once cameras are live and people walk by." />}
        <Pager page={t.page} pageSize={t.pageSize} total={list.data?.total ?? 0} onPage={(p) => t.set({ page: p }, false)} />
      </Card>
      <Dialog open={!!openId} onOpenChange={(o) => !o && t.set({ id: "" }, false)}>
        {openId && (
          <DialogContent title={`Event ${openId}`} className="max-w-xl">
            {one.data && (
              <div className="space-y-3 text-sm">
                <Thumb src={one.data.snapshot_url} alt="snapshot" className="max-h-80 w-full object-contain" />
                <div className="grid grid-cols-2 gap-2">
                  <div><p className="text-xs text-muted-foreground">Who</p>{one.data.employee_name ?? "Unknown"}</div>
                  <div><p className="text-xs text-muted-foreground">Camera</p>{one.data.camera}</div>
                  <div><p className="text-xs text-muted-foreground">Decision</p><DecisionBadge decision={one.data.decision} duplicate={one.data.is_duplicate} /></div>
                  <div><p className="text-xs text-muted-foreground">Score</p><Score value={one.data.score} /></div>
                  <div><p className="text-xs text-muted-foreground">First seen</p>{fmtDateTime(one.data.first_seen_at)}</div>
                  <div><p className="text-xs text-muted-foreground">Decided</p>{fmtDateTime(one.data.decided_at)} ({one.data.time_to_id_s?.toFixed(2)} s)</div>
                  <div><p className="text-xs text-muted-foreground">Embeddings used</p>{one.data.embeds_used}</div>
                </div>
              </div>
            )}
          </DialogContent>
        )}
      </Dialog>
    </div>
  );
}
