import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Loader2, PlugZap } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { Camera } from "@/lib/types";
import { Button, DialogContent, Field, Input, NativeSelect } from "./ui";

type Probe = { ok: boolean; codec?: string; width?: number; height?: number; fps?: number; keyframe_interval_s?: number | null; snapshot_jpeg_b64?: string | null; error?: string | null };
type TestResult = { ok: boolean; main: Probe; sub?: Probe | null; warnings: string[] };

export const CAMERA_HELP = [
  "H.264 (H.265 costs 1.5–2x more CPU to decode)",
  "Keyframe interval (GOP) 0.5 to 1 s",
  "A 720p sub-stream at 10 fps",
  "WDR on for doorways (backlight)",
  "Shutter 1/250 s or faster",
  "NTP time sync on",
];

function ProbeLine({ label, p }: { label: string; p: Probe }) {
  return (
    <div className="flex items-center gap-2 text-xs">
      {p.ok ? <CheckCircle2 className="h-4 w-4 text-success" /> : <AlertTriangle className="h-4 w-4 text-destructive" />}
      <span className="font-medium">{label}</span>
      {p.ok ? (
        <span className="text-muted-foreground">{p.codec} · {p.width}×{p.height} · {p.fps ?? "?"} fps · keyframe every {p.keyframe_interval_s ?? "?"} s</span>
      ) : (
        <span className="text-destructive">{p.error}</span>
      )}
    </div>
  );
}

/** Add or edit a camera: form, Test connection (snapshot, codec, fps, GOP, warnings), Save. */
export function CameraForm({ camera, onDone }: { camera?: Camera; onDone: (c: Camera) => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState(camera?.name ?? "");
  const [location, setLocation] = useState(camera?.location ?? "");
  const [mainUrl, setMainUrl] = useState("");
  const [subUrl, setSubUrl] = useState("");
  const [direction, setDirection] = useState<string>(camera?.direction ?? "in");
  const [test, setTest] = useState<TestResult | null>(null);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runTest = async () => {
    setTesting(true);
    setError(null);
    try {
      const r = await api.post<TestResult>("/api/cameras/test", { main_url: mainUrl || undefined, sub_url: subUrl || undefined, camera_id: camera?.id });
      setTest(r);
      if (!r.ok) toast.error("Could not read a frame from the main stream");
    } catch (e: any) {
      setError(e.message);
    } finally {
      setTesting(false);
    }
  };

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const body: Record<string, unknown> = { name, location: location || null, direction };
      if (mainUrl) body.main_url = mainUrl;
      if (subUrl) body.sub_url = subUrl;
      const c = camera ? await api.patch<Camera>(`/api/cameras/${camera.id}`, body) : await api.post<Camera>("/api/cameras", body);
      toast.success(camera ? `Saved ${c.name}` : `Added ${c.name}; the engine starts it within a few seconds`);
      await qc.invalidateQueries({ queryKey: ["cameras"] });
      onDone(c);
    } catch (e: any) {
      setError(e.message);
      toast.error(e.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <DialogContent title={camera ? `Edit ${camera.name}` : "Add camera"} description="URLs are encrypted at rest and never shown in full again." className="max-w-2xl">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Name" htmlFor="cam-name"><Input id="cam-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Main gate" /></Field>
        <Field label="Location" htmlFor="cam-loc"><Input id="cam-loc" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Ground floor" /></Field>
        <div className="sm:col-span-2">
          <Field label="Main RTSP URL" htmlFor="cam-main" hint={camera ? `Current: ${camera.main_url_masked}. Leave empty to keep it.` : "rtsp://host:554/… with the camera user and password before the host"}>
            <Input id="cam-main" value={mainUrl} onChange={(e) => setMainUrl(e.target.value)} autoComplete="off" spellCheck={false} />
          </Field>
        </div>
        <div className="sm:col-span-2">
          <Field label="Sub-stream URL (optional)" htmlFor="cam-sub" hint={camera?.sub_url_masked ? `Current: ${camera.sub_url_masked}` : "A 720p sub-stream lets the CPU profile decode much less."}>
            <Input id="cam-sub" value={subUrl} onChange={(e) => setSubUrl(e.target.value)} autoComplete="off" spellCheck={false} />
          </Field>
        </div>
        <Field label="Direction" htmlFor="cam-dir">
          <NativeSelect id="cam-dir" value={direction} onChange={(e) => setDirection(e.target.value)}>
            <option value="in">in (sets first in)</option>
            <option value="out">out (sets last out)</option>
            <option value="both">both</option>
          </NativeSelect>
        </Field>
      </div>
      {test && (
        <div className="space-y-2 rounded-md border p-3" data-testid="camera-test-result">
          <ProbeLine label="Main" p={test.main} />
          {test.sub && <ProbeLine label="Sub" p={test.sub} />}
          {test.warnings.map((w) => (
            <p key={w} className="flex items-start gap-2 text-xs text-warning"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />{w}</p>
          ))}
          {test.main.snapshot_jpeg_b64 && <img alt="snapshot" className="max-h-48 rounded border" src={`data:image/jpeg;base64,${test.main.snapshot_jpeg_b64}`} />}
        </div>
      )}
      <details className="text-xs text-muted-foreground">
        <summary className="cursor-pointer">Camera settings that matter</summary>
        <ul className="mt-1 list-disc pl-5">{CAMERA_HELP.map((h) => <li key={h}>{h}</li>)}</ul>
      </details>
      {error && <p className="text-sm text-destructive">{error}</p>}
      <div className="flex justify-end gap-2">
        <Button variant="outline" onClick={runTest} disabled={testing || (!mainUrl && !camera)}>
          {testing ? <Loader2 className="animate-spin" /> : <PlugZap />} Test connection
        </Button>
        <Button onClick={save} disabled={saving || !name || (!camera && !mainUrl)}>
          {saving && <Loader2 className="animate-spin" />} Save
        </Button>
      </div>
    </DialogContent>
  );
}
