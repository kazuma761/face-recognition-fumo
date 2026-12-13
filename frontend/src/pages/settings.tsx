import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Copy, Loader2, Plus, RefreshCw, Send, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useLive } from "@/lib/live";
import { useDepartments, useShifts } from "@/lib/org";
import type { User } from "@/lib/types";
import { fmtBytes, fmtDateTime } from "@/lib/utils";
import { Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Confirm, Field, Input, Label, NativeSelect, Switch, TBody, TD, TH, THead, TR, Table, Tabs, TabsContent, TabsList, TabsTrigger, Textarea } from "@/components/ui";
import { EmptyState, PageHeader } from "@/components/common";

type Dict = Record<string, any>;
type FieldSpec = { key: string; label: string; hint?: string; type?: "number" | "bool" | "text" | "password" | "time"; step?: number; nullable?: boolean };

function useSetting(key: string) {
  return useQuery({ queryKey: ["setting", key], queryFn: () => api.get<Dict>(`/api/settings/${key}`) });
}

/** Edits a settings object field by field and PUTs the whole object; the engine applies it live. */
function SettingsForm({ skey, fields, extra }: { skey: string; fields: FieldSpec[]; extra?: (v: Dict, set: (k: string, x: any) => void) => React.ReactNode }) {
  const { isAdmin } = useAuth();
  const qc = useQueryClient();
  const q = useSetting(skey);
  const [v, setV] = useState<Dict | null>(null);
  const [saving, setSaving] = useState(false);
  const [errors, setErrors] = useState<string | null>(null);
  useEffect(() => { if (q.data) setV(q.data); }, [q.data]);
  if (!v) return <Loader2 className="h-5 w-5 animate-spin" />;
  const set = (k: string, x: any) => setV((o) => ({ ...o!, [k]: x }));
  const dirty = JSON.stringify(v) !== JSON.stringify(q.data);
  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {fields.map((f) => (
          <div key={f.key}>
            {f.type === "bool" ? (
              <label className="flex items-center gap-3 pt-6 text-sm">
                <Switch checked={!!v[f.key]} onCheckedChange={(c) => set(f.key, c)} disabled={!isAdmin} aria-label={f.label} />
                <span>{f.label}{f.hint && <span className="block text-xs text-muted-foreground">{f.hint}</span>}</span>
              </label>
            ) : (
              <Field label={f.label} htmlFor={`${skey}-${f.key}`} hint={f.hint}>
                <Input
                  id={`${skey}-${f.key}`}
                  disabled={!isAdmin}
                  type={f.type === "number" ? "number" : f.type === "password" ? "password" : f.type === "time" ? "time" : "text"}
                  step={f.step ?? "any"}
                  value={v[f.key] ?? ""}
                  placeholder={f.nullable ? "profile default" : undefined}
                  onChange={(e) => set(f.key, f.type === "number" ? (e.target.value === "" ? (f.nullable ? null : "") : Number(e.target.value)) : e.target.value)}
                />
              </Field>
            )}
          </div>
        ))}
      </div>
      {extra?.(v, set)}
      {errors && <pre className="whitespace-pre-wrap text-xs text-destructive">{errors}</pre>}
      {isAdmin && (
        <div className="flex gap-2">
          <Button disabled={!dirty || saving} onClick={async () => {
            setSaving(true);
            setErrors(null);
            try {
              const r = await api.put<Dict>(`/api/settings/${skey}`, v);
              qc.setQueryData(["setting", skey], r);
              setV(r);
              toast.success("Saved; the engine applies it live");
            } catch (e: any) {
              setErrors(e.message);
              toast.error("Not saved: check the values");
            } finally {
              setSaving(false);
            }
          }}>{saving && <Loader2 className="animate-spin" />} Save</Button>
          <Button variant="outline" disabled={!dirty} onClick={() => setV(q.data!)}>Discard</Button>
        </div>
      )}
    </div>
  );
}

function RecognitionStats() {
  const s = useQuery({ queryKey: ["rec-stats"], queryFn: () => api.get<Dict>("/api/settings/recognition/stats") });
  if (!s.data) return null;
  const buckets: Dict = {};
  for (const h of s.data.histogram as Dict[]) {
    const k = h.from.toFixed(2);
    buckets[k] = buckets[k] ?? { bin: k, recognized: 0, unknown: 0 };
    buckets[k][h.decision] = h.count;
  }
  const data = Object.values(buckets).sort((a: any, b: any) => Number(a.bin) - Number(b.bin));
  return (
    <Card>
      <CardHeader>
        <CardTitle>What these thresholds did, last 7 days</CardTitle>
        <CardDescription>
          {s.data.recognized} recognised · {s.data.unknown} unknown · {s.data.recognized_within_0_05_of_accept_single} recognised within 0.05 of accept_single · {s.data.unknown_within_0_05_of_accept_mean} unknown within 0.05 of accept_mean
        </CardDescription>
      </CardHeader>
      <CardContent className="h-56">
        {data.length === 0 ? <p className="text-sm text-muted-foreground">No scored events yet.</p> : (
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -20 }}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="hsl(var(--border))" />
              <XAxis dataKey="bin" tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }} />
              <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }} />
              <Tooltip contentStyle={{ background: "hsl(var(--popover))", border: "1px solid hsl(var(--border))", borderRadius: 6, fontSize: 12 }} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Bar dataKey="recognized" name="recognised" stackId="a" fill="hsl(var(--success))" />
              <Bar dataKey="unknown" stackId="a" fill="hsl(var(--destructive))" />
            </BarChart>
          </ResponsiveContainer>
        )}
      </CardContent>
    </Card>
  );
}

function ShiftsAndDepartments() {
  const { isAdmin } = useAuth();
  const qc = useQueryClient();
  const shifts = useShifts();
  const depts = useDepartments();
  const [s, setS] = useState({ name: "", start_time: "09:00", end_time: "18:00", grace_minutes: 10 });
  const [d, setD] = useState("");
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader><CardTitle>Shifts</CardTitle><CardDescription>A shift that ends before it starts is a night shift.</CardDescription></CardHeader>
        <Table>
          <THead><TR><TH>Name</TH><TH>Start</TH><TH>End</TH><TH>Grace</TH><TH /></TR></THead>
          <TBody>
            {(shifts.data ?? []).map((x: any) => (
              <TR key={x.id}>
                <TD>{x.name}{x.night && <Badge variant="secondary" className="ml-2">night</Badge>}</TD><TD>{x.start_time}</TD><TD>{x.end_time}</TD><TD>{x.grace_minutes} min</TD>
                <TD>{isAdmin && <Confirm trigger={<Button variant="ghost" size="icon" aria-label="Delete shift"><Trash2 /></Button>} title={`Delete shift ${x.name}?`} description="Employees on this shift keep their history and get no shift." onConfirm={async () => { try { await api.del(`/api/shifts/${x.id}`); await qc.invalidateQueries({ queryKey: ["shifts"] }); } catch (e: any) { toast.error(e.message); } }} />}</TD>
              </TR>
            ))}
          </TBody>
        </Table>
        {isAdmin && (
          <CardContent className="flex flex-wrap items-end gap-2 border-t pt-4">
            <Field label="Name" htmlFor="sh-name"><Input id="sh-name" value={s.name} onChange={(e) => setS({ ...s, name: e.target.value })} className="w-32" /></Field>
            <Field label="Start" htmlFor="sh-start"><Input id="sh-start" type="time" value={s.start_time} onChange={(e) => setS({ ...s, start_time: e.target.value })} /></Field>
            <Field label="End" htmlFor="sh-end"><Input id="sh-end" type="time" value={s.end_time} onChange={(e) => setS({ ...s, end_time: e.target.value })} /></Field>
            <Field label="Grace min" htmlFor="sh-grace"><Input id="sh-grace" type="number" value={s.grace_minutes} onChange={(e) => setS({ ...s, grace_minutes: Number(e.target.value) })} className="w-20" /></Field>
            <Button disabled={!s.name} onClick={async () => { try { await api.post("/api/shifts", s); setS({ ...s, name: "" }); await qc.invalidateQueries({ queryKey: ["shifts"] }); toast.success("Shift added"); } catch (e: any) { toast.error(e.message); } }}><Plus /> Add</Button>
          </CardContent>
        )}
      </Card>
      <Card>
        <CardHeader><CardTitle>Departments</CardTitle></CardHeader>
        <Table>
          <THead><TR><TH>Name</TH><TH className="text-right">Employees</TH><TH /></TR></THead>
          <TBody>
            {(depts.data ?? []).map((x: any) => (
              <TR key={x.id}>
                <TD>{x.name}</TD><TD className="text-right">{x.employees ?? ""}</TD>
                <TD>{isAdmin && <Confirm trigger={<Button variant="ghost" size="icon" aria-label="Delete department"><Trash2 /></Button>} title={`Delete department ${x.name}?`} description="Its employees keep their records and get no department." onConfirm={async () => { try { await api.del(`/api/departments/${x.id}`); await qc.invalidateQueries({ queryKey: ["departments"] }); } catch (e: any) { toast.error(e.message); } }} />}</TD>
              </TR>
            ))}
          </TBody>
        </Table>
        {isAdmin && (
          <CardContent className="flex items-end gap-2 border-t pt-4">
            <Field label="New department" htmlFor="dp-name"><Input id="dp-name" value={d} onChange={(e) => setD(e.target.value)} /></Field>
            <Button disabled={!d} onClick={async () => { try { await api.post("/api/departments", { name: d }); setD(""); await qc.invalidateQueries({ queryKey: ["departments"] }); } catch (e: any) { toast.error(e.message); } }}><Plus /> Add</Button>
          </CardContent>
        )}
      </Card>
    </div>
  );
}

function Notifications() {
  const [testing, setTesting] = useState<string | null>(null);
  return (
    <SettingsForm
      skey="notifications"
      fields={[
        { key: "enabled", label: "Notifications on", type: "bool", hint: "Master switch. Off by default: nothing is sent until an admin turns it on." },
        { key: "rule_employee_late", label: "Email the department when someone is late", type: "bool" },
        { key: "smtp_host", label: "SMTP host" }, { key: "smtp_port", label: "SMTP port", type: "number", step: 1 },
        { key: "smtp_user", label: "SMTP user" }, { key: "smtp_password", label: "SMTP password", type: "password", hint: "*** means stored; type to replace, clear to remove" },
        { key: "smtp_starttls", label: "STARTTLS", type: "bool" }, { key: "sender", label: "Sender address" },
        { key: "webhook_url", label: "Webhook URL", hint: "Receives every decided pass as signed JSON" }, { key: "webhook_secret", label: "Webhook secret", type: "password" },
      ]}
      extra={(v, set) => (
        <div className="space-y-3">
          <Field label="Unknown-face alerts on camera ids (comma separated)" htmlFor="n-unk">
            <Input id="n-unk" value={(v.rule_unknown_cameras ?? []).join(",")} onChange={(e) => set("rule_unknown_cameras", e.target.value.split(",").map((x) => Number(x.trim())).filter((x) => Number.isFinite(x) && x > 0))} />
          </Field>
          <Field label="Recipients by department (JSON: {&quot;Sales&quot;: [&quot;lead@example.com&quot;]})" htmlFor="n-rcp">
            <Textarea id="n-rcp" defaultValue={JSON.stringify(v.recipients_by_department ?? {}, null, 1)} onBlur={(e) => { try { set("recipients_by_department", JSON.parse(e.target.value || "{}")); } catch { toast.error("Recipients: not valid JSON"); } }} />
          </Field>
          <div className="flex gap-2">
            {(["email", "webhook"] as const).map((ch) => (
              <Button key={ch} variant="outline" size="sm" disabled={!!testing} onClick={async () => {
                setTesting(ch);
                try {
                  const r = await api.post<Dict>(`/api/settings/notifications/test?channel=${ch}`);
                  r.ok ? toast.success(`Test ${ch} sent`) : toast.error(`Test ${ch} failed: ${r.error ?? "unknown error"}`);
                } catch (e: any) {
                  toast.error(e.message);
                } finally {
                  setTesting(null);
                }
              }}>{testing === ch ? <Loader2 className="animate-spin" /> : <Send />} Send test {ch}</Button>
            ))}
          </div>
        </div>
      )}
    />
  );
}

function Users() {
  const { user: me } = useAuth();
  const qc = useQueryClient();
  const users = useQuery({ queryKey: ["users"], queryFn: () => api.get<User[]>("/api/users") });
  const [n, setN] = useState({ email: "", password: "", role: "viewer" });
  return (
    <Card>
      <Table>
        <THead><TR><TH>Email</TH><TH>Role</TH><TH>Last login</TH><TH /></TR></THead>
        <TBody>
          {(users.data ?? []).map((u) => (
            <TR key={u.id}>
              <TD>{u.email}{u.id === me?.id && <Badge variant="secondary" className="ml-2">you</Badge>}</TD>
              <TD>
                <NativeSelect className="w-28" value={u.role} disabled={u.id === me?.id} aria-label="Role" onChange={async (e) => { try { await api.patch(`/api/users/${u.id}`, { role: e.target.value }); await qc.invalidateQueries({ queryKey: ["users"] }); toast.success("Role changed"); } catch (er: any) { toast.error(er.message); } }}>
                  <option value="admin">admin</option><option value="viewer">viewer</option>
                </NativeSelect>
              </TD>
              <TD className="text-muted-foreground">{fmtDateTime(u.last_login_at)}</TD>
              <TD>{u.id !== me?.id && <Confirm trigger={<Button variant="ghost" size="icon" aria-label="Delete user"><Trash2 /></Button>} title={`Delete ${u.email}?`} description="They can no longer sign in. Their past actions stay in the audit log." onConfirm={async () => { try { await api.del(`/api/users/${u.id}`); await qc.invalidateQueries({ queryKey: ["users"] }); } catch (e: any) { toast.error(e.message); } }} />}</TD>
            </TR>
          ))}
        </TBody>
      </Table>
      <CardContent className="flex flex-wrap items-end gap-2 border-t pt-4">
        <Field label="Email" htmlFor="u-email"><Input id="u-email" type="email" value={n.email} onChange={(e) => setN({ ...n, email: e.target.value })} /></Field>
        <Field label="Password (10+ characters)" htmlFor="u-pw"><Input id="u-pw" type="password" autoComplete="new-password" value={n.password} onChange={(e) => setN({ ...n, password: e.target.value })} /></Field>
        <Field label="Role" htmlFor="u-role"><NativeSelect id="u-role" value={n.role} onChange={(e) => setN({ ...n, role: e.target.value })}><option value="viewer">viewer</option><option value="admin">admin</option></NativeSelect></Field>
        <Button disabled={!n.email || n.password.length < 10} onClick={async () => { try { await api.post("/api/users", n); setN({ email: "", password: "", role: "viewer" }); await qc.invalidateQueries({ queryKey: ["users"] }); toast.success("User added"); } catch (e: any) { toast.error(e.message); } }}><Plus /> Add user</Button>
      </CardContent>
    </Card>
  );
}

function System() {
  const { status } = useLive();
  const sys = useQuery({ queryKey: ["system"], queryFn: () => api.get<Dict>("/api/system/status"), refetchInterval: 10000 });
  const backup = useQuery({ queryKey: ["backup"], queryFn: () => api.get<Dict>("/api/system/backup") });
  const [job, setJob] = useState<string | null>(null);
  const jobQ = useQuery({ queryKey: ["job", job], queryFn: () => api.get<Dict>(`/api/jobs/${job}`), enabled: !!job, refetchInterval: (q) => (q.state.data?.state === "done" || q.state.data?.state === "error" ? false : 1000) });
  const [model, setModel] = useState("w600k_mbf");
  const s = sys.data;
  const ok = (b?: boolean) => <Badge variant={b ? "success" : "destructive"}>{b ? "ok" : "down"}</Badge>;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader><CardTitle>Status</CardTitle></CardHeader>
        <CardContent className="space-y-2 text-sm">
          <p className="flex items-center justify-between">Engine {status && status.online !== false ? <Badge variant="success">{(status.device ?? "engine").toUpperCase()} · {status.cameras_live} live</Badge> : <Badge variant="destructive">offline</Badge>}</p>
          <p className="flex items-center justify-between">Database {s ? ok(s.database?.ok) : "…"}</p>
          {s?.database?.ok && <p className="text-xs text-muted-foreground">Postgres {s.database.version} · pgvector {s.database.pgvector} · {fmtBytes(s.database.size_bytes)}</p>}
          <p className="flex items-center justify-between">Redis {s ? ok(s.redis?.ok) : "…"}</p>
          <p className="flex items-center justify-between">MediaMTX relay {s ? ok(s.mediamtx?.ok) : "…"}</p>
          {s?.disk && <p className="flex items-center justify-between">Disk free <span>{fmtBytes(s.disk.free)} of {fmtBytes(s.disk.total)}</span></p>}
          {s?.versions && <p className="text-xs text-muted-foreground">Python {s.versions.python} · onnxruntime {s.versions.onnxruntime_api} · {s.versions.platform}</p>}
          {status?.models && <p className="text-xs text-muted-foreground">Models: {Object.values(status.models).join(", ")}</p>}
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Actions</CardTitle></CardHeader>
        <CardContent className="space-y-3 text-sm">
          <div className="flex items-center justify-between gap-2">
            <span>Reload every face template into the engine</span>
            <Button variant="outline" size="sm" onClick={async () => { await api.post("/api/system/resync"); toast.success("Engine asked to resync"); }}><RefreshCw /> Resync</Button>
          </div>
          <div className="flex items-center justify-between gap-2">
            <span>Delete data past its retention now</span>
            <Button variant="outline" size="sm" onClick={async () => { const r = await api.post<Dict>("/api/system/retention/run"); toast.success(`Retention: ${JSON.stringify(r)}`); }}>Run retention</Button>
          </div>
          <div className="flex items-center justify-between gap-2">
            <span>Re-embed all stored photos with</span>
            <div className="flex gap-2">
              <NativeSelect value={model} onChange={(e) => setModel(e.target.value)} className="w-36" aria-label="Model"><option value="w600k_mbf">w600k_mbf</option><option value="w600k_r50">w600k_r50</option></NativeSelect>
              <Button variant="outline" size="sm" onClick={async () => { const r = await api.post<{ job_id: string }>("/api/system/reembed", { model }); setJob(r.job_id); }}>Re-embed</Button>
            </div>
          </div>
          {jobQ.data && <p className="text-xs text-muted-foreground">Job {jobQ.data.state} {jobQ.data.progress ?? 0}/{jobQ.data.total ?? "?"} {jobQ.data.error ?? ""}</p>}
        </CardContent>
      </Card>
      <Card className="lg:col-span-2">
        <CardHeader><CardTitle>Backup</CardTitle><CardDescription>{backup.data?.note}</CardDescription></CardHeader>
        <CardContent className="space-y-2">
          {backup.data && ["pg_dump", "docker"].map((k) => (
            <div key={k} className="flex items-center gap-2">
              <code className="flex-1 overflow-x-auto rounded bg-muted px-2 py-1 text-xs">{backup.data[k]}</code>
              <Button variant="ghost" size="icon" aria-label="Copy" onClick={() => { void navigator.clipboard.writeText(backup.data![k]); toast.success("Copied"); }}><Copy /></Button>
            </div>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}

function Retention() {
  const sys = useQuery({ queryKey: ["system"], queryFn: () => api.get<Dict>("/api/system/status") });
  return (
    <div className="space-y-4">
      <SettingsForm skey="retention" fields={[
        { key: "events_days", label: "Keep events (days)", type: "number", step: 1 },
        { key: "snapshots_days", label: "Keep snapshots (days)", type: "number", step: 1 },
        { key: "unknown_days", label: "Keep unknown faces (days)", type: "number", step: 1 },
        { key: "live_crops_days", label: "Keep live crops (days)", type: "number", step: 1 },
        { key: "run_at", label: "Run daily at", type: "time" },
      ]} />
      {sys.data?.data_dirs && (
        <Card>
          <CardHeader><CardTitle>Disk use</CardTitle></CardHeader>
          <Table>
            <THead><TR><TH>Folder</TH><TH className="text-right">Files</TH><TH className="text-right">Size</TH></TR></THead>
            <TBody>{Object.entries(sys.data.data_dirs as Dict).map(([k, x]) => <TR key={k}><TD>{k}</TD><TD className="text-right">{x.files}</TD><TD className="text-right">{fmtBytes(x.bytes)}</TD></TR>)}</TBody>
          </Table>
        </Card>
      )}
    </div>
  );
}

export function SettingsPage() {
  const { isAdmin } = useAuth();
  if (!isAdmin) return <EmptyState title="Settings are for admins" hint="Ask an admin to change thresholds, cameras or users." />;
  return (
    <div>
      <PageHeader title="Settings" description="Changes apply live; device and recogniser model changes need an engine restart." />
      <Tabs defaultValue="recognition">
        <TabsList className="mb-4 flex-wrap">
          {["recognition", "pipeline", "site", "notifications", "retention", "users", "system"].map((t) => <TabsTrigger key={t} value={t} className="capitalize">{t === "site" ? "Site & shifts" : t}</TabsTrigger>)}
        </TabsList>
        <TabsContent value="recognition" className="space-y-4">
          <Card><CardContent className="p-4">
            <SettingsForm skey="recognition" fields={[
              { key: "accept_single", label: "Accept on one score ≥", type: "number", step: 0.01 },
              { key: "accept_mean", label: "Accept on 2+ agreeing, mean ≥", type: "number", step: 0.01 },
              { key: "min_margin", label: "Lead over the 2nd person ≥", type: "number", step: 0.01 },
              { key: "min_face_px", label: "Min face size (px)", type: "number", step: 1 },
              { key: "min_det_score", label: "Min detector score", type: "number", step: 0.01 },
              { key: "max_yaw", label: "Max head turn (0..1)", type: "number", step: 0.01 },
              { key: "min_blur", label: "Min sharpness", type: "number", step: 1 },
              { key: "embeds_identified", label: "CPU: embeddings when identified", type: "number", step: 1 },
              { key: "embeds_unknown", label: "CPU: embeddings before unknown", type: "number", step: 1 },
              { key: "gpu_embeds_max", label: "GPU: max embeddings", type: "number", step: 1 },
              { key: "dedupe_s", label: "Same person again within (s) is a duplicate", type: "number", step: 1 },
              { key: "unknown_cluster_min", label: "Group unknowns at similarity ≥", type: "number", step: 0.01 },
              { key: "auto_enrich", label: "Learn new faces from confident passes", type: "bool" },
            ]} />
          </CardContent></Card>
          <RecognitionStats />
        </TabsContent>
        <TabsContent value="pipeline"><Card><CardContent className="p-4">
          <SettingsForm skey="pipeline" fields={[
            { key: "fps_idle", label: "Frames per second, idle", type: "number", step: 0.5, nullable: true, hint: "Empty = the profile's value" },
            { key: "fps_active", label: "Frames per second, motion", type: "number", step: 0.5, nullable: true },
            { key: "motion_threshold", label: "Motion pixel threshold", type: "number", step: 1 },
            { key: "motion_min_pct", label: "Motion: % of zone changed", type: "number", step: 0.1 },
            { key: "motion_hold_s", label: "Keep active after motion (s)", type: "number", step: 0.5 },
          ]} />
        </CardContent></Card></TabsContent>
        <TabsContent value="site" className="space-y-4">
          <Card><CardContent className="p-4"><SettingsForm skey="site" fields={[{ key: "timezone", label: "Site time zone (IANA)", hint: "e.g. Asia/Kolkata; work dates use this" }]} /></CardContent></Card>
          <ShiftsAndDepartments />
        </TabsContent>
        <TabsContent value="notifications"><Card><CardContent className="p-4"><Notifications /></CardContent></Card></TabsContent>
        <TabsContent value="retention"><Card><CardContent className="p-4"><Retention /></CardContent></Card></TabsContent>
        <TabsContent value="users"><Users /></TabsContent>
        <TabsContent value="system"><System /></TabsContent>
      </Tabs>
      <Label className="sr-only">settings</Label>
    </div>
  );
}
