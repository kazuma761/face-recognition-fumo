import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ArrowLeft, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useDepartments, useShifts } from "@/lib/org";
import type { Employee, Face } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Button, Card, CardContent, CardHeader, CardTitle, Field, Input, NativeSelect, Skeleton, Textarea } from "@/components/ui";
import { PageHeader, Thumb } from "@/components/common";
import { FaceCapture } from "@/components/face-capture";

type Form = { employee_code: string; full_name: string; email: string; phone: string; department_id: string; designation: string; shift_id: string; status: string; notes: string };
const EMPTY: Form = { employee_code: "", full_name: "", email: "", phone: "", department_id: "", designation: "", shift_id: "", status: "active", notes: "" };

export function EmployeeFormPage() {
  const { id } = useParams();
  const [sp, setSp] = useSearchParams();
  const nav = useNavigate();
  const qc = useQueryClient();
  const editing = !!id;
  const step = sp.get("step") === "faces" && id ? 2 : 1;
  const depts = useDepartments();
  const shifts = useShifts();
  const emp = useQuery({ queryKey: ["employee", id], queryFn: () => api.get<Employee>(`/api/employees/${id}`), enabled: editing });
  const faces = useQuery({ queryKey: ["faces", id], queryFn: () => api.get<{ enrolled: Face[]; auto: Face[] }>(`/api/employees/${id}/faces`), enabled: editing });
  const [f, setF] = useState<Form>(EMPTY);
  const [saving, setSaving] = useState(false);
  const [errors, setErrors] = useState<string | null>(null);
  useEffect(() => {
    const e = emp.data;
    if (e) setF({ employee_code: e.employee_code, full_name: e.full_name, email: e.email ?? "", phone: e.phone ?? "", department_id: e.department_id ? String(e.department_id) : "", designation: e.designation ?? "", shift_id: e.shift_id ? String(e.shift_id) : "", status: e.status, notes: e.notes ?? "" });
  }, [emp.data]);
  const set = (k: keyof Form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => setF((x) => ({ ...x, [k]: e.target.value }));

  const save = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setSaving(true);
    setErrors(null);
    const body = {
      employee_code: f.employee_code.trim(), full_name: f.full_name.trim(), email: f.email.trim() || null, phone: f.phone.trim() || null,
      department_id: f.department_id ? Number(f.department_id) : null, designation: f.designation.trim() || null,
      shift_id: f.shift_id ? Number(f.shift_id) : null, status: f.status, notes: f.notes.trim() || null,
    };
    try {
      const e = editing ? await api.patch<Employee>(`/api/employees/${id}`, body) : await api.post<Employee>("/api/employees", body);
      toast.success(editing ? "Details saved" : `${e.full_name} added; now add face photos`);
      await qc.invalidateQueries({ queryKey: ["employees"] });
      await qc.invalidateQueries({ queryKey: ["employee", e.id] });
      if (editing) setSp({ step: "faces" });
      else nav(`/employees/${e.id}/edit?step=faces`, { replace: true });
    } catch (err: any) {
      setErrors(err.message);
      toast.error(err.message);
    } finally {
      setSaving(false);
    }
  };

  if (editing && emp.isLoading) return <Skeleton className="h-96 w-full" />;
  const enrolled = faces.data?.enrolled ?? [];
  return (
    <div className="max-w-4xl">
      <PageHeader
        title={editing ? `Edit ${emp.data?.full_name ?? ""}` : "Add employee"}
        description="Step 1: details. Step 2: 3 to 10 face photos."
        actions={<Button variant="ghost" asChild><Link to={editing ? `/employees/${id}` : "/employees"}><ArrowLeft /> Back</Link></Button>}
      />
      <div className="mb-4 flex gap-2 text-sm">
        <button className={cn("rounded-md px-3 py-1", step === 1 ? "bg-primary text-primary-foreground" : "bg-muted")} onClick={() => setSp({})}>1. Details</button>
        <button disabled={!editing} className={cn("rounded-md px-3 py-1 disabled:opacity-50", step === 2 ? "bg-primary text-primary-foreground" : "bg-muted")} onClick={() => setSp({ step: "faces" })}>2. Faces</button>
      </div>
      {step === 1 ? (
        <Card>
          <CardContent className="p-4">
            <form className="grid gap-4 sm:grid-cols-2" onSubmit={save}>
              <Field label="Employee code *" htmlFor="code"><Input id="code" required value={f.employee_code} onChange={set("employee_code")} /></Field>
              <Field label="Full name *" htmlFor="name"><Input id="name" required value={f.full_name} onChange={set("full_name")} /></Field>
              <Field label="Email" htmlFor="email"><Input id="email" type="email" value={f.email} onChange={set("email")} /></Field>
              <Field label="Phone" htmlFor="phone"><Input id="phone" value={f.phone} onChange={set("phone")} /></Field>
              <Field label="Department" htmlFor="dept">
                <NativeSelect id="dept" value={f.department_id} onChange={set("department_id")}>
                  <option value="">—</option>
                  {(depts.data ?? []).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                </NativeSelect>
              </Field>
              <Field label="Designation" htmlFor="desig"><Input id="desig" value={f.designation} onChange={set("designation")} /></Field>
              <Field label="Shift" htmlFor="shift">
                <NativeSelect id="shift" value={f.shift_id} onChange={set("shift_id")}>
                  <option value="">—</option>
                  {(shifts.data ?? []).map((s) => <option key={s.id} value={s.id}>{s.name} ({s.start_time}–{s.end_time})</option>)}
                </NativeSelect>
              </Field>
              <Field label="Status" htmlFor="status">
                <NativeSelect id="status" value={f.status} onChange={set("status")}>
                  <option value="active">Active</option>
                  <option value="inactive">Inactive (removed from the cameras)</option>
                </NativeSelect>
              </Field>
              <div className="sm:col-span-2"><Field label="Notes" htmlFor="notes"><Textarea id="notes" value={f.notes} onChange={set("notes")} /></Field></div>
              {errors && <p className="text-sm text-destructive sm:col-span-2">{errors}</p>}
              <div className="sm:col-span-2"><Button type="submit" disabled={saving}>{saving && <Loader2 className="animate-spin" />} {editing ? "Save details" : "Save and add faces"}</Button></div>
            </form>
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-4">
          <FaceCapture employeeId={id!} onSaved={() => { void qc.invalidateQueries({ queryKey: ["faces", id] }); void qc.invalidateQueries({ queryKey: ["employees"] }); }} />
          <Card>
            <CardHeader><CardTitle>Accepted faces ({enrolled.length}{enrolled.length < 3 ? ", at least 3 needed" : ""})</CardTitle></CardHeader>
            <CardContent className="flex flex-wrap gap-2" data-testid="accepted-faces">
              {enrolled.length === 0 ? <p className="text-sm text-muted-foreground">No faces yet.</p> : enrolled.map((x) => (
                <div key={x.id} className="text-center">
                  <Thumb src={x.crop_url} alt="face" className="h-20 w-20" />
                  <p className="text-[10px] text-muted-foreground">q {x.quality.toFixed(2)} · {x.source}</p>
                </div>
              ))}
            </CardContent>
          </Card>
          <Button asChild variant="outline"><Link to={`/employees/${id}`}>Done</Link></Button>
        </div>
      )}
    </div>
  );
}
