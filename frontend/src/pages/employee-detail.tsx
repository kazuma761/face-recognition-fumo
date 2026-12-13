import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, ChevronLeft, ChevronRight, Pencil, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api, type Page } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Employee, EventRow, Face } from "@/lib/types";
import { ago, cn, fmtDateTime, fmtTime } from "@/lib/utils";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Confirm, Skeleton } from "@/components/ui";
import { DecisionBadge, EmptyState, PageHeader, Score, Thumb } from "@/components/common";

type Day = { work_date: string; status: string; first_in_at: string | null; last_out_at: string | null };
type Audit = { id: number; action: string; detail: any; at: string; by: string | null };

function monthStr(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function Calendar({ empId }: { empId: string }) {
  const [month, setMonth] = useState(() => new Date(new Date().getFullYear(), new Date().getMonth(), 1));
  const m = monthStr(month);
  const days = useQuery({ queryKey: ["emp-att", empId, m], queryFn: () => api.get<Day[]>(`/api/employees/${empId}/attendance?month=${m}`) });
  const by = new Map((days.data ?? []).map((d) => [d.work_date, d]));
  const first = new Date(month);
  const lead = (first.getDay() + 6) % 7;
  const n = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate();
  const cells = [...Array(lead).fill(null), ...Array.from({ length: n }, (_, i) => i + 1)];
  const color = (s?: string) => s === "present" ? "bg-success/20 text-success" : s === "late" ? "bg-warning/20 text-warning" : s === "manual" ? "bg-primary/15 text-primary" : "";
  return (
    <Card>
      <CardHeader className="flex-row items-center justify-between space-y-0">
        <CardTitle>Attendance</CardTitle>
        <div className="flex items-center gap-1 text-sm">
          <Button variant="ghost" size="icon" aria-label="Previous month" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}><ChevronLeft /></Button>
          <span className="w-28 text-center">{month.toLocaleDateString([], { month: "long", year: "numeric" })}</span>
          <Button variant="ghost" size="icon" aria-label="Next month" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}><ChevronRight /></Button>
        </div>
      </CardHeader>
      <CardContent>
        <div className="grid grid-cols-7 gap-1 text-center text-xs">
          {["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => <div key={d} className="py-1 text-muted-foreground">{d}</div>)}
          {cells.map((d, i) => {
            if (d === null) return <div key={i} />;
            const key = `${m}-${String(d).padStart(2, "0")}`;
            const r = by.get(key);
            return (
              <div key={i} className={cn("rounded-md border p-1", color(r?.status))} title={r ? `${r.status}: in ${fmtTime(r.first_in_at)} · out ${fmtTime(r.last_out_at)}` : "no record"}>
                <div className="font-medium">{d}</div>
                <div className="truncate text-[10px]">{r?.first_in_at ? fmtTime(r.first_in_at).slice(0, 5) : ""}</div>
              </div>
            );
          })}
        </div>
        <div className="mt-2 flex gap-3 text-xs text-muted-foreground">
          <span className="flex items-center gap-1"><span className="h-2 w-2 rounded bg-success" />present</span>
          <span className="flex items-center gap-1"><span className="h-2 w-2 rounded bg-warning" />late</span>
          <span className="flex items-center gap-1"><span className="h-2 w-2 rounded bg-primary" />manual</span>
        </div>
      </CardContent>
    </Card>
  );
}

function FaceGallery({ title, faces, empId, canEdit, empName }: { title: string; faces: Face[]; empId: string; canEdit: boolean; empName: string }) {
  const qc = useQueryClient();
  return (
    <div>
      <p className="mb-2 text-xs font-medium text-muted-foreground">{title} ({faces.length})</p>
      {faces.length === 0 ? <p className="text-sm text-muted-foreground">None.</p> : (
        <div className="flex flex-wrap gap-3">
          {faces.map((f) => (
            <div key={f.id} className="space-y-1 text-center">
              <Thumb src={f.image_url ?? f.crop_url} alt="face" className="h-24 w-24" />
              <p className="text-[10px] text-muted-foreground">q {f.quality.toFixed(2)} · {f.source}</p>
              {canEdit && (
                <Confirm
                  trigger={<Button variant="ghost" size="sm" className="h-6 text-xs text-destructive"><Trash2 className="!h-3 !w-3" />Remove</Button>}
                  title="Remove this face?"
                  description={`This face of ${empName} stops being used on all cameras within a second.`}
                  confirmLabel="Remove face"
                  onConfirm={async () => {
                    await api.del(`/api/employees/${empId}/faces/${f.id}`);
                    toast.success("Face removed");
                    await qc.invalidateQueries({ queryKey: ["faces", empId] });
                    await qc.invalidateQueries({ queryKey: ["employee", empId] });
                  }}
                />
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function EmployeeDetailPage() {
  const { id } = useParams();
  const { isAdmin } = useAuth();
  const nav = useNavigate();
  const qc = useQueryClient();
  const emp = useQuery({ queryKey: ["employee", id], queryFn: () => api.get<Employee>(`/api/employees/${id}`) });
  const faces = useQuery({ queryKey: ["faces", id], queryFn: () => api.get<{ enrolled: Face[]; auto: Face[] }>(`/api/employees/${id}/faces`) });
  const events = useQuery({ queryKey: ["emp-events", id], queryFn: () => api.get<Page<EventRow>>(`/api/events?employee_id=${id}&page_size=12`) });
  const audit = useQuery({ queryKey: ["emp-audit", id], queryFn: () => api.get<Audit[]>(`/api/employees/${id}/audit?limit=30`) });
  const e = emp.data;
  if (emp.isLoading) return <Skeleton className="h-96 w-full" />;
  if (!e) return <EmptyState title="Employee not found" action={<Button asChild variant="outline"><Link to="/employees">Back</Link></Button>} />;
  return (
    <div className="space-y-4">
      <PageHeader
        title={e.full_name}
        description={`${e.employee_code}${e.designation ? ` · ${e.designation}` : ""}${e.department ? ` · ${e.department}` : ""}`}
        actions={
          <>
            <Button variant="ghost" asChild><Link to="/employees"><ArrowLeft /> Employees</Link></Button>
            {isAdmin && <Button variant="outline" asChild><Link to={`/employees/${e.id}/edit`}><Pencil /> Edit</Link></Button>}
            {isAdmin && <Button variant="outline" asChild><Link to={`/employees/${e.id}/edit?step=faces`}>Add faces</Link></Button>}
            {isAdmin && (
              <Confirm
                trigger={<Button variant="destructive"><Trash2 /> Delete</Button>}
                title={`Delete ${e.full_name}?`}
                description={`This deletes ${e.full_name} (${e.employee_code}), their faces and attendance. Past passes stay as events without a name. This cannot be undone.`}
                onConfirm={async () => {
                  await api.del(`/api/employees/${e.id}`);
                  toast.success(`${e.full_name} deleted`);
                  await qc.invalidateQueries({ queryKey: ["employees"] });
                  nav("/employees");
                }}
              />
            )}
          </>
        }
      />
      <div className="grid gap-4 lg:grid-cols-[320px_1fr]">
        <Card>
          <CardContent className="space-y-3 p-4 text-sm">
            <Thumb src={e.profile_photo_url} alt={e.full_name} className="aspect-square w-full" />
            <div className="flex items-center gap-2"><Badge variant={e.status === "active" ? "success" : "secondary"}>{e.status}</Badge>{(e.face_count ?? faces.data?.enrolled.length ?? 0) < 3 && <Badge variant="warning">needs faces</Badge>}</div>
            <dl className="grid grid-cols-[90px_1fr] gap-y-1">
              <dt className="text-muted-foreground">Email</dt><dd className="truncate">{e.email ?? "—"}</dd>
              <dt className="text-muted-foreground">Phone</dt><dd>{e.phone ?? "—"}</dd>
              <dt className="text-muted-foreground">Shift</dt><dd>{e.shift ?? "—"}</dd>
              <dt className="text-muted-foreground">Last seen</dt><dd>{ago(e.last_seen)}</dd>
              <dt className="text-muted-foreground">Added</dt><dd>{fmtDateTime(e.created_at)}</dd>
            </dl>
            {e.notes && <p className="whitespace-pre-wrap text-muted-foreground">{e.notes}</p>}
          </CardContent>
        </Card>
        <div className="space-y-4">
          <Card>
            <CardHeader><CardTitle>Faces</CardTitle></CardHeader>
            <CardContent className="space-y-4">
              {faces.isLoading ? <Skeleton className="h-24 w-full" /> : (
                <>
                  <FaceGallery title="Enrolled" faces={faces.data?.enrolled ?? []} empId={e.id} canEdit={isAdmin} empName={e.full_name} />
                  <FaceGallery title="Learned from cameras" faces={faces.data?.auto ?? []} empId={e.id} canEdit={isAdmin} empName={e.full_name} />
                </>
              )}
            </CardContent>
          </Card>
          <Calendar empId={e.id} />
        </div>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader><CardTitle>Recent sightings</CardTitle></CardHeader>
          <CardContent>
            {(events.data?.items ?? []).length === 0 ? <p className="text-sm text-muted-foreground">Not seen by any camera yet.</p> : (
              <ul className="space-y-2">
                {events.data!.items.map((ev) => (
                  <li key={ev.id} className="flex items-center gap-3 text-sm">
                    <Thumb src={ev.snapshot_url} alt="" className="h-12 w-12" />
                    <div className="flex-1"><p>{ev.camera}</p><p className="text-xs text-muted-foreground">{fmtDateTime(ev.decided_at)}</p></div>
                    <DecisionBadge decision={ev.decision} duplicate={ev.is_duplicate} />
                    <Score value={ev.score} />
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>History</CardTitle></CardHeader>
          <CardContent>
            {(audit.data ?? []).length === 0 ? <p className="text-sm text-muted-foreground">No changes recorded.</p> : (
              <ul className="space-y-1.5 text-sm">
                {audit.data!.map((a) => (
                  <li key={a.id} className="flex justify-between gap-2">
                    <span><Badge variant="secondary" className="mr-2">{a.action}</Badge>{a.by ?? "system"}</span>
                    <span className="text-xs text-muted-foreground">{fmtDateTime(a.at)}</span>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
