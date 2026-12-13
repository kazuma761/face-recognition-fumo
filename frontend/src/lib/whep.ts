// Minimal WHEP client for MediaMTX: POST an SDP offer to <webrtc>/<path>/whep with the short-lived
// media token as a Bearer token (checked by /api/media-auth), set the answer, reconnect on failure.
import { api } from "./api";

type MediaToken = { token: string; webrtc_base: string; expires_in: number; at: number };
let cached: MediaToken | null = null;

export async function mediaToken(): Promise<MediaToken> {
  if (cached && Date.now() - cached.at < (cached.expires_in - 60) * 1000) return cached;
  const t = await api.get<Omit<MediaToken, "at">>("/api/auth/media-token");
  cached = { ...t, at: Date.now() };
  return cached;
}

export type WhepState = "connecting" | "playing" | "retrying" | "error";

export class WhepPlayer {
  private pc: RTCPeerConnection | null = null;
  private stopped = false;
  private timer: number | undefined;
  private attempt = 0;
  private resource: string | null = null;

  constructor(private video: HTMLVideoElement, private path: string, private onState: (s: WhepState, msg?: string) => void) {}

  start() {
    this.stopped = false;
    void this.connect();
  }

  stop() {
    this.stopped = true;
    window.clearTimeout(this.timer);
    this.teardown();
  }

  private teardown() {
    if (this.resource) fetch(this.resource, { method: "DELETE" }).catch(() => undefined);
    this.resource = null;
    this.pc?.close();
    this.pc = null;
  }

  private retry(msg: string) {
    this.teardown();
    if (this.stopped) return;
    this.onState("retrying", msg);
    const delay = Math.min(10_000, 1000 * 2 ** this.attempt++);
    this.timer = window.setTimeout(() => void this.connect(), delay);
  }

  private async connect() {
    if (this.stopped) return;
    this.onState("connecting");
    try {
      const tok = await mediaToken();
      const pc = new RTCPeerConnection({ bundlePolicy: "max-bundle" });
      this.pc = pc;
      pc.addTransceiver("video", { direction: "recvonly" });
      pc.addTransceiver("audio", { direction: "recvonly" });
      pc.ontrack = (ev) => {
        if (ev.track.kind !== "video") return;
        this.video.srcObject = ev.streams[0] ?? new MediaStream([ev.track]);
        this.video.play().catch(() => undefined);
      };
      pc.onconnectionstatechange = () => {
        if (pc !== this.pc) return;
        if (pc.connectionState === "connected") {
          this.attempt = 0;
          this.onState("playing");
        } else if (pc.connectionState === "failed" || pc.connectionState === "disconnected") {
          this.retry(`connection ${pc.connectionState}`);
        }
      };
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      await waitIce(pc);
      const url = `${tok.webrtc_base.replace(/\/$/, "")}/${this.path}/whep`;
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/sdp", Authorization: `Bearer ${tok.token}` },
        body: pc.localDescription!.sdp,
      });
      if (!res.ok) throw new Error(res.status === 404 ? "stream not available" : `WHEP ${res.status}`);
      const loc = res.headers.get("Location");
      if (loc) this.resource = new URL(loc, url).toString();
      await pc.setRemoteDescription({ type: "answer", sdp: await res.text() });
    } catch (e) {
      this.retry(e instanceof Error ? e.message : String(e));
    }
  }
}

function waitIce(pc: RTCPeerConnection, ms = 1500) {
  return new Promise<void>((resolve) => {
    if (pc.iceGatheringState === "complete") return resolve();
    const t = window.setTimeout(resolve, ms);
    pc.addEventListener("icegatheringstatechange", () => {
      if (pc.iceGatheringState === "complete") {
        window.clearTimeout(t);
        resolve();
      }
    });
  });
}
