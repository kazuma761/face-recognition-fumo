import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarCheck, Download, Pencil } from "lucide-react";
import { toast } from "sonner";
import { api, qs, type Page } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useDepartments, useShifts } from "@/lib/org";
import { fmtDate, fmtTime, todayISO } from "@/lib/utils";
import { Badge, Button, Card, Dialog, DialogContent, Field, Input, NativeSelect, TBody, TD, TH, THead, TR, Table } from "@/components/ui";
import { EmptyState, PageHeader, Pager, SearchBox, SkeletonRows, useTableParams } from "@/components/common";

type Row = { employee_id: string; employee_code: string; full_name: string; department: string | null; shift: string | null; work_date: string; first_in_at: string | null; last_out_at: string | null; hours: number | null; status: string };

const toLocalInput = (iso: string | null) => (iso ? iso.slice(0, 16) : "");

function EditDialog({ row, onDone }: { row: Row; onDone: () => void }) {
  const [inAt, setIn] = useState(toLocalInput(row.first_in_at));
  const [outAt, setOut] = useState(toLocalInput(row.last_out_at));
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <DialogContent title={`Correct ${row.full_name}, ${fmtDate(row.work_date)}`} description="Sets the status to manual; the engine will not change this day any more. Your name is recorded.">
      <div className="grid gap-3">
        <Field label="First in" htmlFor="in"><Input id="in" type="datetime-local" value={inAt} onChange={(e) => setIn(e.target.value)} /></Field>
        <Field label="Last out" htmlFor="out"><Input id="out" type="datetime-local" value={outAt} onChange={(e) => setOut(e.target.value)} /></Field>
        <Field label="Note" htmlFor="note"><Input id="note" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Reason for the correction" /></Field>
      </div>
      <div className="flex justify-end gap-2">
        <Button disabled={busy} onClick={async () => {
          setBusy(true);
          try {
            const tz = (d: string) => (d ? new Date(d).toISOString() : null);
            await api.patch(`/api/attendance/${row.employee_id}/${row.work_date}`, { first_in_at: tz(inAt), last_out_at: tz(outAt), note: note || null });
            toast.success("Attendance corrected");
            onDone();
          } catch (e: any) {
            toast.error(e.message);
          } finally {
            setBusy(false);
          }
        }}>Save correction</Button>
      </div>
    </DialogContent>
  );
}

export function AttendancePage() {
  const { isAdmin } = useAuth();
  const qc = useQueryClient();
  const t = useTableParams({ date_from: todayISO(), date_to: todayISO(), sort: "full_name", order: "asc" });
  const depts = useDepartments();
  const shifts = useShifts();
  const [editing, setEditing] = useState<Row | null>(null);
  const params = { date_from: t.get("date_from"), date_to: t.get("date_to"), department_id: t.get("department_id"), shift_id: t.get("shift_id"), status: t.get("status"), q: t.q, page: t.page, page_size: 50, sort: t.sort, order: t.order };
  const list = useQuery({ queryKey: ["attendance", params], queryFn: () => api.get<Page<Row>>(`/api/attendance${qs(params)}`), placeholderData: (p) => p });
  const items = list.data?.items ?? [];
  const variant = (s: string) => (s === "present" ? "success" : s === "late" ? "warning" : s === "manual" ? "default" : "destructive") as any;
  return (
    <div>
      <PageHeader
        title="Attendance"
        description="First in and last out per shift, from recognised passes."
        actions={<Button variant="outline" asChild><a href={`/api/attendance${qs({ ...params, page: undefined, page_size: undefined, format: "csv" })}`}><Download /> Export CSV</a></Button>}
      />
      <Card>
        <div className="flex flex-wrap items-center gap-2 border-b p-3">
          <SearchBox value={t.q} onChange={(v) => t.set({ q: v })} placeholder="Search employee" />
          <Input type="date" className="w-auto" value={params.date_from} onChange={(e) => t.set({ date_from: e.target.value })} aria-label="From" />
          <span className="text-muted-foreground">to</span>
          <Input type="date" className="w-auto" value={params.date_to} onChange={(e) => t.set({ date_to: e.target.value })} aria-label="To" />
          <NativeSelect className="w-auto" value={params.department_id} onChange={(e) => t.set({ department_id: e.target.value })} aria-label="Department">
            <option value="">All departments</option>
            {(depts.data ?? []).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </NativeSelect>
          <NativeSelect className="w-auto" value={params.shift_id} onChange={(e) => t.set({ shift_id: e.target.value })} aria-label="Shift">
            <option value="">All shifts</option>
            {(shifts.data ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </NativeSelect>
          <NativeSelect className="w-auto" value={params.status} onChange={(e) => t.set({ status: e.target.value })} aria-label="Status">
            <option value="">Any status</option><option value="present">Present</option><option value="late">Late</option><option value="absent">Absent</option><option value="manual">Manual</option>
          </NativeSelect>
        </div>
        <Table>
          <THead><TR><TH>Date</TH><TH>Employee</TH><TH>Department</TH><TH>Shift</TH><TH>First in</TH><TH>Last out</TH><TH className="text-right">Hours</TH><TH>Status</TH>{isAdmin && <TH />}</TR></THead>
          <TBody>
            {list.isLoading ? <SkeletonRows cols={8} /> : items.map((r) => (
              <TR key={`${r.employee_id}-${r.work_date}`} data-testid="attendance-row">
                <TD className="whitespace-nowrap">{fmtDate(r.work_date)}</TD>
                <TD><span className="font-medium">{r.full_name}</span> <span className="text-xs text-muted-foreground">{r.employee_code}</span></TD>
                <TD className="text-muted-foreground">{r.department ?? "—"}</TD>
                <TD className="text-muted-foreground">{r.shift ?? "—"}</TD>
                <TD className="tabular-nums">{fmtTime(r.first_in_at)}</TD>
                <TD className="tabular-nums">{fmtTime(r.last_out_at)}</TD>
                <TD className="text-right tabular-nums">{r.hours ?? "—"}</TD>
                <TD><Badge variant={variant(r.status)}>{r.status}</Badge></TD>
                {isAdmin && <TD><Button variant="ghost" size="icon" aria-label="Correct" onClick={() => setEditing(r)}><Pencil /></Button></TD>}
              </TR>
            ))}
          </TBody>
        </Table>
        {!list.isLoading && items.length === 0 && <EmptyState icon={<CalendarCheck />} title="No rows for these dates" hint="Add employees first; days without a pass show as absent." />}
        <Pager page={t.page} pageSize={50} total={list.data?.total ?? 0} onPage={(p) => t.set({ page: p }, false)} />
      </Card>
      <Dialog open={!!editing} onOpenChange={(o) => !o && setEditing(null)}>
        {editing && <EditDialog row={editing} onDone={() => { setEditing(null); void qc.invalidateQueries({ queryKey: ["attendance"] }); }} />}
      </Dialog>
    </div>
  );
}
