import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Loader2, Maximize2, VideoOff } from "lucide-react";
import { useChannel } from "@/lib/live";
import type { Camera, OverlayMsg, OverlayTrack } from "@/lib/types";
import { WhepPlayer, type WhepState } from "@/lib/whep";
import { cn } from "@/lib/utils";
import { StateBadge } from "./common";

const COLORS = { known: "#16a34a", pending: "#f59e0b", unknown: "#dc2626" } as const;

/** Area the video is actually drawn in (object-fit: contain -> letterboxing). */
function drawnRect(video: HTMLVideoElement) {
  const cw = video.clientWidth;
  const ch = video.clientHeight;
  const vw = video.videoWidth || 16;
  const vh = video.videoHeight || 9;
  const scale = Math.min(cw / vw, ch / vh);
  const w = vw * scale;
  const h = vh * scale;
  return { x: (cw - w) / 2, y: (ch - h) / 2, w, h, cw, ch };
}

export function CameraTile({ camera, main = false, link = true, className }: { camera: Camera; main?: boolean; link?: boolean; className?: string }) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const tracksRef = useRef<{ tracks: OverlayTrack[]; at: number }>({ tracks: [], at: 0 });
  const [state, setState] = useState<WhepState>("connecting");
  const [msg, setMsg] = useState<string | undefined>();
  const path = main || !camera.has_sub ? camera.main_path : camera.sub_path!;

  useEffect(() => {
    const v = videoRef.current;
    if (!v || !camera.enabled) return;
    const p = new WhepPlayer(v, path, (s, m) => {
      setState(s);
      setMsg(m);
    });
    p.start();
    return () => p.stop();
  }, [path, camera.enabled]);

  useChannel<OverlayMsg>(`overlay:${camera.id}`, (m) => {
    tracksRef.current = { tracks: m.tracks, at: performance.now() };
  });

  // draw loop: boxes fade out after 1 s without updates
  useEffect(() => {
    let raf = 0;
    const draw = () => {
      raf = requestAnimationFrame(draw);
      const v = videoRef.current;
      const c = canvasRef.current;
      if (!v || !c) return;
      const r = drawnRect(v);
      const dpr = window.devicePixelRatio || 1;
      if (c.width !== Math.round(r.cw * dpr) || c.height !== Math.round(r.ch * dpr)) {
        c.width = Math.round(r.cw * dpr);
        c.height = Math.round(r.ch * dpr);
      }
      const ctx = c.getContext("2d")!;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, r.cw, r.ch);
      const age = (performance.now() - tracksRef.current.at) / 1000;
      if (age > 1.0) return;
      ctx.globalAlpha = age < 0.6 ? 1 : Math.max(0, 1 - (age - 0.6) / 0.4);
      ctx.font = "600 12px ui-sans-serif, system-ui, sans-serif";
      for (const t of tracksRef.current.tracks) {
        const [x1, y1, x2, y2] = t.box;
        const x = r.x + x1 * r.w;
        const y = r.y + y1 * r.h;
        const w = (x2 - x1) * r.w;
        const h = (y2 - y1) * r.h;
        const col = COLORS[t.state] ?? COLORS.pending;
        ctx.strokeStyle = col;
        ctx.lineWidth = 2;
        ctx.strokeRect(x, y, w, h);
        const label = t.state === "pending" ? "…" : t.state === "unknown" ? "Unknown" : t.label;
        const text = t.score != null && t.state === "known" ? `${label} ${t.score.toFixed(2)}` : label;
        const tw = ctx.measureText(text).width + 8;
        ctx.fillStyle = col;
        ctx.fillRect(x, Math.max(0, y - 18), tw, 18);
        ctx.fillStyle = "#fff";
        ctx.fillText(text, x + 4, Math.max(13, y - 5));
      }
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, []);

  const body = (
    <div className={cn("group relative aspect-video w-full overflow-hidden rounded-lg border bg-black", className)} data-testid={`tile-${camera.id}`} data-state={state}>
      <video ref={videoRef} className="h-full w-full object-contain" muted playsInline autoPlay />
      <canvas ref={canvasRef} className="pointer-events-none absolute inset-0 h-full w-full" />
      <div className="absolute left-2 top-2 flex items-center gap-2">
        <span className="rounded bg-black/60 px-2 py-0.5 text-xs font-medium text-white">{camera.name}</span>
        <StateBadge state={camera.enabled ? camera.health?.state : "disabled"} />
      </div>
      {!camera.enabled ? (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-1 text-sm text-white/70"><VideoOff className="h-6 w-6" />Disabled</div>
      ) : state !== "playing" ? (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-1 text-xs text-white/70">
          <Loader2 className="h-5 w-5 animate-spin" />
          {state === "retrying" ? `Reconnecting${msg ? ` (${msg})` : ""}` : "Connecting…"}
        </div>
      ) : null}
      {link && (
        <span className="absolute bottom-2 right-2 rounded bg-black/60 p-1 text-white opacity-0 transition-opacity group-hover:opacity-100">
          <Maximize2 className="h-3.5 w-3.5" />
        </span>
      )}
    </div>
  );
  return link ? <Link to={`/cameras/${camera.id}`} aria-label={`Open ${camera.name}`}>{body}</Link> : body;
}
