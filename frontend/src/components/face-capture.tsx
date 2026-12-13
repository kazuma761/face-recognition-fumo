// Step 2 of adding an employee: webcam (guided 5 shots with live checks), upload, or pick a crop
// from a live camera. Every photo is checked on the server; results show accepted / rejected.
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Camera as CamIcon, CheckCircle2, Loader2, Upload, Video, XCircle } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { Camera } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Badge, Button, Card, CardContent, NativeSelect, Tabs, TabsContent, TabsList, TabsTrigger } from "./ui";
import { Thumb } from "./common";

type Rejected = { label: string; reasons: string[]; overridable?: boolean };
type Confirmation = { label: string; message: string };
type EnrollResult = { accepted: { label: string; template_id: string }[]; rejected: Rejected[]; needs_confirmation: Confirmation[]; warnings: string[]; face_count?: number };
type Check = { status: "good" | "adjust" | "no_face" | "two_faces" | "error"; message: string; problems?: string[] };

const SHOTS = ["straight", "slightly left", "slightly right", "slightly up", "slightly down"];

function ResultList({ res, onConfirm, onOverride }: { res: EnrollResult; onConfirm?: () => void; onOverride?: () => void }) {
  return (
    <div className="space-y-1 text-sm" data-testid="enroll-result">
      {res.accepted.length > 0 && <p className="flex items-center gap-2 text-success"><CheckCircle2 className="h-4 w-4" />{res.accepted.length} photo(s) accepted</p>}
      {res.rejected.map((r, i) => (
        <p key={i} className="flex items-start gap-2 text-destructive"><XCircle className="mt-0.5 h-4 w-4 shrink-0" /><span><b>{r.label}</b>: {r.reasons.join(", ")}</span></p>
      ))}
      {res.needs_confirmation.length > 0 && (
        <div className="rounded-md border border-warning/50 bg-warning/10 p-2">
          {res.needs_confirmation.map((c, i) => <p key={i} className="text-warning"><b>{c.label}</b>: {c.message}</p>)}
          {onConfirm && <Button size="sm" variant="outline" className="mt-2" onClick={onConfirm}>It is this person; save anyway</Button>}
        </div>
      )}
      {onOverride && res.rejected.some((r) => r.overridable) && (
        <Button size="sm" variant="outline" onClick={onOverride}>The photos are this person; save anyway</Button>
      )}
      {res.warnings.map((w, i) => <p key={i} className="text-xs text-muted-foreground">{w}</p>)}
    </div>
  );
}

export function FaceCapture({ employeeId, onSaved }: { employeeId: string; onSaved: () => void }) {
  const [last, setLast] = useState<{ res: EnrollResult; form: () => FormData } | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (makeForm: () => FormData, extra: Record<string, string> = {}) => {
    setBusy(true);
    try {
      const f = makeForm();
      for (const [k, v] of Object.entries(extra)) f.set(k, v);
      const res = await api.form<EnrollResult>(`/api/employees/${employeeId}/faces`, f);
      setLast({ res, form: makeForm });
      if (res.accepted.length) {
        toast.success(`${res.accepted.length} face(s) saved; live on all cameras within a second`);
        onSaved();
      } else if (res.needs_confirmation.length) {
        toast.warning("Possible duplicate: please confirm");
      } else {
        toast.error("No photo was accepted");
      }
      return res;
    } catch (e: any) {
      toast.error(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardContent className="space-y-4 p-4">
        <Tabs defaultValue="upload">
          <TabsList>
            <TabsTrigger value="upload"><Upload className="mr-1.5 h-4 w-4" />Upload</TabsTrigger>
            <TabsTrigger value="webcam"><Video className="mr-1.5 h-4 w-4" />Webcam</TabsTrigger>
            <TabsTrigger value="camera"><CamIcon className="mr-1.5 h-4 w-4" />Live camera</TabsTrigger>
          </TabsList>
          <TabsContent value="upload"><UploadPane busy={busy} submit={submit} /></TabsContent>
          <TabsContent value="webcam"><WebcamPane busy={busy} submit={submit} /></TabsContent>
          <TabsContent value="camera"><LiveCameraPane busy={busy} submit={submit} /></TabsContent>
        </Tabs>
        {last && (
          <ResultList
            res={last.res}
            onConfirm={last.res.needs_confirmation.length ? () => void submit(last.form, { confirm_duplicate: "true" }) : undefined}
            onOverride={() => void submit(last.form, { override_same_person: "true", confirm_duplicate: "true" })}
          />
        )}
      </CardContent>
    </Card>
  );
}

type SubmitFn = (f: () => FormData, extra?: Record<string, string>) => Promise<EnrollResult | undefined>;

function UploadPane({ busy, submit }: { busy: boolean; submit: SubmitFn }) {
  const [files, setFiles] = useState<File[]>([]);
  const previews = files.map((f) => URL.createObjectURL(f));
  useEffect(() => () => previews.forEach((p) => URL.revokeObjectURL(p)), [files]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="space-y-3">
      <label className="flex cursor-pointer flex-col items-center justify-center gap-1 rounded-md border border-dashed p-6 text-sm text-muted-foreground hover:bg-accent">
        <Upload className="h-5 w-5" />
        Choose JPG, PNG or WebP photos (up to 10, 10 MB each)
        <input
          type="file"
          className="sr-only"
          accept="image/jpeg,image/png,image/webp"
          multiple
          data-testid="face-upload"
          onChange={(e) => setFiles(Array.from(e.target.files ?? []).slice(0, 10))}
        />
      </label>
      {files.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {previews.map((p, i) => <img key={i} src={p} alt={files[i].name} className="h-20 w-20 rounded object-cover" />)}
        </div>
      )}
      <Button
        disabled={busy || files.length === 0}
        onClick={async () => {
          const res = await submit(() => {
            const f = new FormData();
            files.forEach((x) => f.append("files", x, x.name));
            f.set("source", "upload");
            return f;
          });
          if (res?.accepted.length) setFiles([]);
        }}
      >
        {busy && <Loader2 className="animate-spin" />} Check and save {files.length || ""} photo(s)
      </Button>
    </div>
  );
}

function WebcamPane({ busy, submit }: { busy: boolean; submit: SubmitFn }) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [check, setCheck] = useState<Check | null>(null);
  const [shots, setShots] = useState<{ blob: Blob; url: string; label: string }[]>([]);
  const [error, setError] = useState<string | null>(null);
  const shot = SHOTS[Math.min(shots.length, SHOTS.length - 1)];

  const grab = (): Promise<Blob | null> => {
    const v = videoRef.current;
    if (!v || !v.videoWidth) return Promise.resolve(null);
    const c = document.createElement("canvas");
    c.width = v.videoWidth;
    c.height = v.videoHeight;
    c.getContext("2d")!.drawImage(v, 0, 0);
    return new Promise((r) => c.toBlob((b) => r(b), "image/jpeg", 0.92));
  };

  useEffect(() => {
    if (!stream) return;
    let stop = false;
    let inflight = false;
    const t = window.setInterval(async () => {
      if (inflight || stop) return;
      inflight = true;
      try {
        const b = await grab();
        if (!b) return;
        const f = new FormData();
        f.append("file", b, "frame.jpg");
        const r = await api.form<Check>("/api/enroll/check", f);
        if (!stop) setCheck(r);
      } catch {
        /* keep trying */
      } finally {
        inflight = false;
      }
    }, 500);
    return () => {
      stop = true;
      window.clearInterval(t);
    };
  }, [stream]);

  useEffect(() => () => stream?.getTracks().forEach((t) => t.stop()), [stream]);

  const start = async () => {
    setError(null);
    try {
      const s = await navigator.mediaDevices.getUserMedia({ video: { width: 1280, height: 720 }, audio: false });
      setStream(s);
      if (videoRef.current) {
        videoRef.current.srcObject = s;
        await videoRef.current.play();
      }
    } catch (e: any) {
      setError(e?.message ?? "Camera not available");
    }
  };

  const good = check?.status === "good";
  return (
    <div className="space-y-3">
      <div className="relative aspect-video max-w-xl overflow-hidden rounded-md border bg-black">
        <video ref={videoRef} muted playsInline className="h-full w-full object-contain" />
        {!stream && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-2">
            <Button onClick={start}><Video /> Start webcam</Button>
            {error && <p className="text-xs text-red-300">{error}</p>}
          </div>
        )}
        {stream && (
          <div className={cn("absolute bottom-2 left-2 rounded px-2 py-1 text-sm font-medium text-white", good ? "bg-green-600" : "bg-black/70")}>
            {check ? check.message : "checking…"}
          </div>
        )}
      </div>
      {stream && (
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="secondary">Shot {Math.min(shots.length + 1, SHOTS.length)} of {SHOTS.length}: look {shot}</Badge>
          <Button
            disabled={!good || shots.length >= SHOTS.length}
            onClick={async () => {
              const b = await grab();
              if (b) setShots((s) => [...s, { blob: b, url: URL.createObjectURL(b), label: `webcam-${s.length + 1}.jpg` }]);
            }}
          >
            Capture
          </Button>
          <Button
            variant="outline"
            disabled={busy || shots.length === 0}
            onClick={async () => {
              const res = await submit(() => {
                const f = new FormData();
                shots.forEach((s) => f.append("files", s.blob, s.label));
                f.set("source", "webcam");
                return f;
              });
              if (res?.accepted.length) setShots([]);
            }}
          >
            {busy && <Loader2 className="animate-spin" />} Save {shots.length} shot(s)
          </Button>
        </div>
      )}
      {shots.length > 0 && <div className="flex gap-2">{shots.map((s) => <img key={s.url} src={s.url} alt={s.label} className="h-16 w-16 rounded object-cover" />)}</div>}
    </div>
  );
}

function LiveCameraPane({ busy, submit }: { busy: boolean; submit: SubmitFn }) {
  const cams = useQuery({ queryKey: ["cameras"], queryFn: () => api.get<{ items: Camera[] }>("/api/cameras") });
  const [camId, setCamId] = useState<string>("");
  const [crops, setCrops] = useState<{ id: string; crop_url: string; image_url: string; quality: number; label?: string; state?: string }[]>([]);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(false);
  const load = async () => {
    if (!camId) return;
    setLoading(true);
    try {
      const r = await api.post<{ crops: typeof crops }>(`/api/enroll/from-camera/${camId}`);
      setCrops(r.crops);
      setPicked(new Set());
      if (!r.crops.length) toast.info("Nobody is tracked on that camera right now");
    } catch (e: any) {
      toast.error(e.message);
    } finally {
      setLoading(false);
    }
  };
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">Ask the person to stand in front of a camera, then pick their face from the best crops of everyone tracked now.</p>
      <div className="flex max-w-md gap-2">
        <NativeSelect value={camId} onChange={(e) => setCamId(e.target.value)} aria-label="Camera">
          <option value="">Choose a camera…</option>
          {(cams.data?.items ?? []).filter((c) => c.enabled).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </NativeSelect>
        <Button variant="outline" onClick={load} disabled={!camId || loading}>{loading && <Loader2 className="animate-spin" />} Show people</Button>
      </div>
      {crops.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {crops.map((c) => (
            <button
              key={c.id}
              onClick={() => setPicked((p) => { const n = new Set(p); n.has(c.id) ? n.delete(c.id) : n.add(c.id); return n; })}
              className={cn("rounded-md border-2 p-1", picked.has(c.id) ? "border-primary" : "border-transparent")}
            >
              <Thumb src={c.image_url} alt="crop" className="h-24 w-24" />
              <p className="mt-1 text-[10px] text-muted-foreground">q {c.quality.toFixed(2)}{c.label ? ` · ${c.label}` : ""}</p>
            </button>
          ))}
        </div>
      )}
      <Button
        disabled={busy || picked.size === 0}
        onClick={() => submit(() => {
          const f = new FormData();
          f.set("source", "camera");
          f.set("live_crops", [...picked].join(","));
          return f;
        })}
      >
        Save {picked.size} picked face(s)
      </Button>
    </div>
  );
}
