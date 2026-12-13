import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ArrowLeft, CheckCircle2, FileUp, Loader2, XCircle } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, TBody, TD, TH, THead, TR, Table } from "@/components/ui";
import { PageHeader } from "@/components/common";

type Row = { line: number; employee_code: string; full_name: string; department?: string; shift?: string; ok: boolean; problems: string[]; warnings: string[]; photos: { file: string; ok: boolean; problems: string[] }[] };
type Preview = { errors: string[]; rows: Row[]; total_rows: number; ok_rows: number; photos_total: number; photos_ok: number; new_departments: string[]; new_shifts: string[]; orphan_photo_codes: string[] };
type Job = { id: string; state: string; total?: number; progress?: number; error?: string; report?: Record<string, any> };

export function EmployeeImportPage() {
  const qc = useQueryClient();
  const [csv, setCsv] = useState<File | null>(null);
  const [zip, setZip] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useQuery({ queryKey: ["job", jobId], queryFn: () => api.get<Job>(`/api/jobs/${jobId}`), enabled: !!jobId, refetchInterval: (q) => (q.state.data?.state === "done" || q.state.data?.state === "error" ? false : 1000) });
  useEffect(() => {
    if (job.data?.state === "done") {
      toast.success("Import finished");
      void qc.invalidateQueries({ queryKey: ["employees"] });
    }
  }, [job.data?.state, qc]);
  const form = () => {
    const f = new FormData();
    f.append("csv", csv!);
    if (zip) f.append("zip", zip);
    return f;
  };
  const pct = job.data?.total ? Math.round(((job.data.progress ?? 0) / job.data.total) * 100) : 0;
  return (
    <div className="max-w-5xl space-y-4">
      <PageHeader title="Import employees" description="CSV columns: employee_code, full_name, email, phone, department, designation, shift, status, notes. ZIP photos named <code>_<n>.jpg." actions={<Button variant="ghost" asChild><Link to="/employees"><ArrowLeft /> Employees</Link></Button>} />
      <Card>
        <CardContent className="flex flex-wrap items-end gap-4 p-4">
          <label className="text-sm">CSV file<input type="file" accept=".csv,text/csv" className="mt-1 block text-sm" onChange={(e) => { setCsv(e.target.files?.[0] ?? null); setPreview(null); }} /></label>
          <label className="text-sm">Photos ZIP (optional)<input type="file" accept=".zip" className="mt-1 block text-sm" onChange={(e) => { setZip(e.target.files?.[0] ?? null); setPreview(null); }} /></label>
          <Button disabled={!csv || busy} onClick={async () => {
            setBusy(true);
            try {
              setPreview(await api.form<Preview>("/api/employees/import?dry_run=true", form()));
            } catch (e: any) {
              toast.error(e.message);
            } finally {
              setBusy(false);
            }
          }}>{busy ? <Loader2 className="animate-spin" /> : <FileUp />} Preview (dry run)</Button>
        </CardContent>
      </Card>
      {preview && (
        <Card>
          <CardHeader className="flex-row items-center justify-between space-y-0">
            <CardTitle>{preview.ok_rows} of {preview.total_rows} rows OK · {preview.photos_ok} of {preview.photos_total} photos usable</CardTitle>
            <Button disabled={preview.ok_rows === 0 || !!jobId} onClick={async () => {
              try {
                const r = await api.form<{ job_id: string }>("/api/employees/import?dry_run=false", form());
                setJobId(r.job_id);
              } catch (e: any) {
                toast.error(e.message);
              }
            }}>Import</Button>
          </CardHeader>
          <CardContent className="space-y-2">
            {preview.errors.map((e) => <p key={e} className="text-sm text-destructive">{e}</p>)}
            {preview.new_departments.length > 0 && <p className="text-sm">New departments: {preview.new_departments.join(", ")}</p>}
            {preview.new_shifts.length > 0 && <p className="text-sm">New shifts: {preview.new_shifts.join(", ")}</p>}
            {preview.orphan_photo_codes.length > 0 && <p className="text-sm text-warning">Photos with no CSV row: {preview.orphan_photo_codes.join(", ")}</p>}
          </CardContent>
          <Table>
            <THead><TR><TH>Line</TH><TH>Code</TH><TH>Name</TH><TH>Result</TH><TH>Photos</TH></TR></THead>
            <TBody>
              {preview.rows.map((r) => (
                <TR key={r.line}>
                  <TD>{r.line}</TD><TD className="font-mono text-xs">{r.employee_code}</TD><TD>{r.full_name}</TD>
                  <TD>
                    {r.ok ? <span className="flex items-center gap-1 text-success"><CheckCircle2 className="h-4 w-4" />OK</span> : <span className="flex items-center gap-1 text-destructive"><XCircle className="h-4 w-4" />{r.problems.join(", ")}</span>}
                    {r.warnings.map((w) => <p key={w} className="text-xs text-warning">{w}</p>)}
                  </TD>
                  <TD>{r.photos.map((p) => <Badge key={p.file} variant={p.ok ? "success" : "destructive"} className="mr-1" title={p.problems.join(", ")}>{p.file.split("/").pop()}</Badge>)}</TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </Card>
      )}
      {jobId && job.data && (
        <Card>
          <CardHeader><CardTitle>Import {job.data.state}</CardTitle></CardHeader>
          <CardContent className="space-y-2">
            <div className="h-2 w-full overflow-hidden rounded bg-muted"><div className="h-full bg-primary transition-all" style={{ width: `${job.data.state === "done" ? 100 : pct}%` }} /></div>
            {job.data.error && <p className="text-sm text-destructive">{job.data.error}</p>}
            {job.data.report && <pre className="max-h-64 overflow-auto rounded bg-muted p-2 text-xs">{JSON.stringify(job.data.report, null, 2)}</pre>}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
