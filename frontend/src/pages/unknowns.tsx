import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { HelpCircle, UserPlus, X } from "lucide-react";
import { toast } from "sonner";
import { api, qs, type Page } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Employee } from "@/lib/types";
import { fmtDateTime } from "@/lib/utils";
import { Badge, Button, Card, CardContent, Confirm, Dialog, DialogContent, NativeSelect, Skeleton } from "@/components/ui";
import { EmptyState, PageHeader, Pager, SearchBox, Thumb, useTableParams } from "@/components/common";

type Suggestion = { employee_id: string; full_name: string; employee_code: string; score: number };
type Cluster = { cluster_id: number; times_seen: number; first_seen: string; last_seen: string; cameras: { id: number; name: string }[]; best_crop_url: string | null; best_quality: number | null; suggestions: Suggestion[] };

function AssignDialog({ cluster, onDone }: { cluster: Cluster; onDone: () => void }) {
  const [q, setQ] = useState("");
  const [pick, setPick] = useState<string>(cluster.suggestions[0]?.employee_id ?? "");
  const [busy, setBusy] = useState(false);
  const emps = useQuery({ queryKey: ["emp-search", q], queryFn: () => api.get<Page<Employee>>(`/api/employees${qs({ q, page_size: 20, status: "active" })}`) });
  return (
    <DialogContent title="Assign to an employee" description="The cluster's best crops become face templates and its passes count as attendance.">
      {cluster.suggestions.length > 0 && (
        <div className="space-y-1">
          <p className="text-xs font-medium text-muted-foreground">Suggestions</p>
          {cluster.suggestions.map((s) => (
            <label key={s.employee_id} className="flex items-center gap-2 text-sm">
              <input type="radio" name="pick" checked={pick === s.employee_id} onChange={() => setPick(s.employee_id)} />
              {s.full_name} <span className="text-xs text-muted-foreground">({s.employee_code}) score {s.score.toFixed(2)}</span>
            </label>
          ))}
        </div>
      )}
      <div className="space-y-2">
        <SearchBox value={q} onChange={setQ} placeholder="Find another employee" />
        <NativeSelect value={pick} onChange={(e) => setPick(e.target.value)} aria-label="Employee">
          <option value="">Choose…</option>
          {(emps.data?.items ?? []).map((e) => <option key={e.id} value={e.id}>{e.full_name} ({e.employee_code})</option>)}
          {cluster.suggestions.filter((s) => !(emps.data?.items ?? []).some((e) => e.id === s.employee_id)).map((s) => <option key={s.employee_id} value={s.employee_id}>{s.full_name} ({s.employee_code})</option>)}
        </NativeSelect>
      </div>
      <div className="flex justify-end">
        <Button disabled={!pick || busy} onClick={async () => {
          setBusy(true);
          try {
            const r = await api.post<{ faces: number }>(`/api/unknowns/${cluster.cluster_id}/assign`, { employee_id: pick });
            toast.success(`Assigned; ${r.faces ?? 0} face(s) added`);
            onDone();
          } catch (e: any) {
            toast.error(e.message);
          } finally {
            setBusy(false);
          }
        }}>Assign</Button>
      </div>
    </DialogContent>
  );
}

export function UnknownsPage() {
  const { isAdmin } = useAuth();
  const nav = useNavigate();
  const qc = useQueryClient();
  const t = useTableParams({ sort: "last_seen", order: "desc", status: "new" });
  const [assigning, setAssigning] = useState<Cluster | null>(null);
  const params = { page: t.page, page_size: 24, sort: t.sort, order: t.order, status: t.get("status") };
  const list = useQuery({ queryKey: ["unknowns", params], queryFn: () => api.get<Page<Cluster>>(`/api/unknowns${qs(params)}`), placeholderData: (p) => p });
  const refresh = () => qc.invalidateQueries({ queryKey: ["unknowns"] });
  const items = list.data?.items ?? [];
  return (
    <div>
      <PageHeader title="Unknown faces" description="The same unknown person seen several times is grouped into one card." />
      <div className="mb-3 flex flex-wrap gap-2">
        <NativeSelect className="w-auto" value={params.status} onChange={(e) => t.set({ status: e.target.value })} aria-label="Status">
          <option value="new">New</option><option value="assigned">Assigned</option><option value="dismissed">Dismissed</option>
        </NativeSelect>
        <NativeSelect className="w-auto" value={`${t.sort}:${t.order}`} onChange={(e) => { const [s, o] = e.target.value.split(":"); t.set({ sort: s, order: o }); }} aria-label="Sort">
          <option value="last_seen:desc">Last seen, newest</option>
          <option value="times_seen:desc">Most seen</option>
          <option value="first_seen:asc">First seen, oldest</option>
        </NativeSelect>
      </div>
      {list.isLoading ? (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">{Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-64" />)}</div>
      ) : items.length === 0 ? (
        <Card><EmptyState icon={<HelpCircle />} title="No unknown faces" hint="People the cameras see but cannot match appear here, grouped by person." /></Card>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {items.map((c) => (
            <Card key={c.cluster_id}>
              <CardContent className="space-y-2 p-3">
                <div className="flex gap-3">
                  <Thumb src={c.best_crop_url} alt="unknown face" className="h-24 w-24 shrink-0" />
                  <div className="min-w-0 text-xs">
                    <p className="text-sm font-medium">Seen {c.times_seen}×</p>
                    <p className="text-muted-foreground">first {fmtDateTime(c.first_seen)}</p>
                    <p className="text-muted-foreground">last {fmtDateTime(c.last_seen)}</p>
                    <div className="mt-1 flex flex-wrap gap-1">{c.cameras.map((x) => <Badge key={x.id} variant="secondary">{x.name}</Badge>)}</div>
                  </div>
                </div>
                {c.suggestions.length > 0 && (
                  <div className="text-xs">
                    <p className="text-muted-foreground">May be:</p>
                    {c.suggestions.map((s) => <p key={s.employee_id}>{s.full_name} <span className="text-muted-foreground">({s.score.toFixed(2)})</span></p>)}
                  </div>
                )}
                {isAdmin && params.status === "new" && (
                  <div className="flex flex-wrap gap-1">
                    <Button size="sm" variant="outline" onClick={() => setAssigning(c)}>Assign</Button>
                    <Button size="sm" variant="outline" onClick={() => nav(`/employees/new?cluster=${c.cluster_id}`)}><UserPlus />New employee</Button>
                    <Confirm
                      trigger={<Button size="sm" variant="ghost"><X />Dismiss</Button>}
                      title="Dismiss this unknown person?"
                      description={`Cluster ${c.cluster_id} (seen ${c.times_seen}×) is hidden from this list. Its events stay.`}
                      confirmLabel="Dismiss"
                      onConfirm={async () => { await api.post(`/api/unknowns/${c.cluster_id}/dismiss`); toast.success("Dismissed"); await refresh(); }}
                    />
                  </div>
                )}
              </CardContent>
            </Card>
          ))}
        </div>
      )}
      <Card className="mt-3"><Pager page={t.page} pageSize={24} total={list.data?.total ?? 0} onPage={(p) => t.set({ page: p }, false)} /></Card>
      <Dialog open={!!assigning} onOpenChange={(o) => !o && setAssigning(null)}>
        {assigning && <AssignDialog cluster={assigning} onDone={() => { setAssigning(null); void refresh(); }} />}
      </Dialog>
    </div>
  );
}
