import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { AlertTriangle, FileUp, Plus, Users } from "lucide-react";
import { api, qs, type Page } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useDepartments, useShifts } from "@/lib/org";
import type { Employee } from "@/lib/types";
import { ago } from "@/lib/utils";
import { Badge, Button, Card, NativeSelect, TBody, TD, TH, THead, TR, Table } from "@/components/ui";
import { EmptyState, PageHeader, Pager, SearchBox, SkeletonRows, SortTH, Thumb, useTableParams } from "@/components/common";

export function EmployeesPage() {
  const { isAdmin } = useAuth();
  const nav = useNavigate();
  const t = useTableParams({ sort: "full_name", order: "asc" });
  const depts = useDepartments();
  const shifts = useShifts();
  const params = {
    page: t.page, page_size: t.pageSize, sort: t.sort, order: t.order, q: t.q,
    department_id: t.get("department_id"), shift_id: t.get("shift_id"), status: t.get("status"),
    needs_faces: t.get("needs_faces") === "1" ? "true" : "",
  };
  const list = useQuery({ queryKey: ["employees", params], queryFn: () => api.get<Page<Employee>>(`/api/employees${qs(params)}`), placeholderData: (p) => p });
  const items = list.data?.items ?? [];
  const filtered = !!(t.q || params.department_id || params.shift_id || params.status || params.needs_faces);
  return (
    <div>
      <PageHeader
        title="Employees"
        description="People the cameras recognise. Each needs at least 3 good face photos."
        actions={isAdmin && (
          <>
            <Button variant="outline" asChild><Link to="/employees/import"><FileUp /> Import</Link></Button>
            <Button asChild><Link to="/employees/new"><Plus /> Add employee</Link></Button>
          </>
        )}
      />
      <Card>
        <div className="flex flex-wrap items-center gap-2 border-b p-3">
          <SearchBox value={t.q} onChange={(v) => t.set({ q: v })} placeholder="Search name, code, email" />
          <NativeSelect className="w-auto" value={params.department_id} onChange={(e) => t.set({ department_id: e.target.value })} aria-label="Department">
            <option value="">All departments</option>
            {(depts.data ?? []).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </NativeSelect>
          <NativeSelect className="w-auto" value={params.shift_id} onChange={(e) => t.set({ shift_id: e.target.value })} aria-label="Shift">
            <option value="">All shifts</option>
            {(shifts.data ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </NativeSelect>
          <NativeSelect className="w-auto" value={params.status} onChange={(e) => t.set({ status: e.target.value })} aria-label="Status">
            <option value="">Any status</option>
            <option value="active">Active</option>
            <option value="inactive">Inactive</option>
          </NativeSelect>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={t.get("needs_faces") === "1"} onChange={(e) => t.set({ needs_faces: e.target.checked ? "1" : "" })} />
            Needs faces
          </label>
        </div>
        <Table>
          <THead>
            <TR>
              <TH className="w-14">Photo</TH>
              <SortTH col="employee_code" label="Code" sort={t.sort} order={t.order} onSort={(s, o) => t.set({ sort: s, order: o })} />
              <SortTH col="full_name" label="Name" sort={t.sort} order={t.order} onSort={(s, o) => t.set({ sort: s, order: o })} />
              <TH>Department</TH><TH>Shift</TH>
              <SortTH col="status" label="Status" sort={t.sort} order={t.order} onSort={(s, o) => t.set({ sort: s, order: o })} />
              <TH className="text-right">Faces</TH><TH>Last seen</TH>
            </TR>
          </THead>
          <TBody>
            {list.isLoading ? <SkeletonRows cols={8} /> : items.map((e) => (
              <TR key={e.id} className="cursor-pointer" onClick={() => nav(`/employees/${e.id}`)} data-testid="employee-row">
                <TD><Thumb src={e.profile_photo_url} alt={e.full_name} className="h-9 w-9 rounded-full" /></TD>
                <TD className="font-mono text-xs">{e.employee_code}</TD>
                <TD className="font-medium">{e.full_name}</TD>
                <TD className="text-muted-foreground">{e.department ?? "—"}</TD>
                <TD className="text-muted-foreground">{e.shift ?? "—"}</TD>
                <TD><Badge variant={e.status === "active" ? "success" : "secondary"}>{e.status}</Badge></TD>
                <TD className="text-right" data-testid="face-count">
                  {(e.face_count ?? 0) < 3 ? (
                    <span className="inline-flex items-center gap-1 text-warning" title="Fewer than 3 faces"><AlertTriangle className="h-3.5 w-3.5" />{e.face_count ?? 0}</span>
                  ) : e.face_count}
                </TD>
                <TD className="text-muted-foreground">{ago(e.last_seen)}</TD>
              </TR>
            ))}
          </TBody>
        </Table>
        {!list.isLoading && items.length === 0 && (
          filtered
            ? <EmptyState icon={<Users />} title="No employees match these filters" hint="Clear the search or filters." />
            : <EmptyState icon={<Users />} title="No employees yet" hint="Add one or import a CSV." action={isAdmin && <div className="flex gap-2"><Button size="sm" asChild><Link to="/employees/new">Add employee</Link></Button><Button size="sm" variant="outline" asChild><Link to="/employees/import">Import CSV</Link></Button></div>} />
        )}
        <Pager page={t.page} pageSize={t.pageSize} total={list.data?.total ?? 0} onPage={(p) => t.set({ page: p }, false)} />
      </Card>
    </div>
  );
}
