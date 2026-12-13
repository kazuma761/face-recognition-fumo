import { useEffect, useRef, useState } from "react";
import { Loader2, RefreshCw, Trash2, Undo2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "./ui";

/** Draw a polygon (door zone) on the latest snapshot; stored as 0..1 coordinates. */
export function RoiEditor({ cameraId, roi, readOnly, onSave }: { cameraId: number; roi?: number[][] | null; readOnly?: boolean; onSave: (roi: number[][] | null) => Promise<void> }) {
  const [pts, setPts] = useState<number[][]>(roi ?? []);
  const [src, setSrc] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const imgRef = useRef<HTMLImageElement>(null);
  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const r = await fetch(`/api/cameras/${cameraId}/snapshot`, { credentials: "include" });
      if (!r.ok) throw new Error((await r.json().catch(() => null))?.detail ?? `snapshot failed (${r.status})`);
      const blob = await r.blob();
      setSrc((old) => {
        if (old) URL.revokeObjectURL(old);
        return URL.createObjectURL(blob);
      });
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => {
    void load();
  }, [cameraId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => setPts(roi ?? []), [roi]);
  const click = (e: React.MouseEvent) => {
    if (readOnly || !imgRef.current) return;
    const r = imgRef.current.getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    const y = Math.min(1, Math.max(0, (e.clientY - r.top) / r.height));
    setPts((p) => [...p, [Number(x.toFixed(4)), Number(y.toFixed(4))]]);
  };
  const poly = pts.map((p) => `${p[0] * 100},${p[1] * 100}`).join(" ");
  return (
    <div className="space-y-2">
      <div className="relative overflow-hidden rounded-md border bg-black" onClick={click} style={{ cursor: readOnly ? "default" : "crosshair" }}>
        {src ? <img ref={imgRef} src={src} alt="snapshot" className="w-full select-none" draggable={false} /> : (
          <div className="flex aspect-video items-center justify-center text-sm text-white/70">
            {loading ? <Loader2 className="h-5 w-5 animate-spin" /> : error ?? "No snapshot"}
          </div>
        )}
        {src && (
          <svg className="pointer-events-none absolute inset-0 h-full w-full" viewBox="0 0 100 100" preserveAspectRatio="none">
            {pts.length >= 3 && <polygon points={poly} fill="rgba(34,197,94,0.18)" stroke="#22c55e" strokeWidth="0.4" />}
            {pts.length > 0 && pts.length < 3 && <polyline points={poly} fill="none" stroke="#22c55e" strokeWidth="0.4" />}
            {pts.map((p, i) => <circle key={i} cx={p[0] * 100} cy={p[1] * 100} r="0.8" fill="#22c55e" />)}
          </svg>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="outline" size="sm" onClick={load}><RefreshCw /> New snapshot</Button>
        {!readOnly && (
          <>
            <Button variant="outline" size="sm" onClick={() => setPts((p) => p.slice(0, -1))} disabled={!pts.length}><Undo2 /> Undo point</Button>
            <Button variant="outline" size="sm" onClick={() => setPts([])} disabled={!pts.length}><Trash2 /> Clear</Button>
            <Button
              size="sm"
              disabled={saving || (pts.length > 0 && pts.length < 3)}
              onClick={async () => {
                setSaving(true);
                try {
                  await onSave(pts.length >= 3 ? pts : null);
                  toast.success(pts.length >= 3 ? "Zone saved; applied live" : "Zone cleared; the whole frame is used");
                } finally {
                  setSaving(false);
                }
              }}
            >
              Save zone
            </Button>
            <span className="text-xs text-muted-foreground">Click on the image to add points around the door zone (3 or more).</span>
          </>
        )}
      </div>
    </div>
  );
}
