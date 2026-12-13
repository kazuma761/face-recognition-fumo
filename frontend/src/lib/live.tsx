// One WebSocket to /ws/live for the whole app. Components subscribe to channels ("feed",
// "status", "overlay:<id>"); the provider keeps the server subscription set in sync and reconnects.
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import type { EngineStatus } from "./types";

type Listener = (data: any) => void;

class LiveClient {
  ws: WebSocket | null = null;
  listeners = new Map<string, Set<Listener>>();
  connected = false;
  onState: (c: boolean) => void = () => undefined;
  onReconnect: () => void = () => undefined;
  private retry = 0;
  private closed = false;
  private timer: number | undefined;
  private everConnected = false;

  start() {
    this.closed = false;
    this.connect();
  }

  stop() {
    this.closed = true;
    window.clearTimeout(this.timer);
    this.ws?.close();
  }

  private connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws/live`);
    this.ws = ws;
    ws.onopen = () => {
      this.retry = 0;
      this.connected = true;
      this.onState(true);
      this.sendSubs(true);
      if (this.everConnected) this.onReconnect();
      this.everConnected = true;
    };
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        this.listeners.get(msg.channel)?.forEach((fn) => fn(msg.data));
      } catch {
        /* ignore */
      }
    };
    ws.onclose = () => {
      this.connected = false;
      this.onState(false);
      if (this.closed) return;
      const delay = Math.min(10_000, 500 * 2 ** this.retry++);
      this.timer = window.setTimeout(() => this.connect(), delay);
    };
  }

  private sendSubs(replace = false) {
    if (this.ws?.readyState !== WebSocket.OPEN) return;
    this.ws.send(JSON.stringify({ subscribe: [...this.listeners.keys()], replace }));
  }

  on(channel: string, fn: Listener) {
    let set = this.listeners.get(channel);
    const isNew = !set;
    if (!set) this.listeners.set(channel, (set = new Set()));
    set.add(fn);
    if (isNew) this.sendSubs(false);
    return () => {
      set!.delete(fn);
      if (set!.size === 0) {
        this.listeners.delete(channel);
        if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ unsubscribe: [channel] }));
      }
    };
  }
}

type LiveCtx = { client: LiveClient; connected: boolean; status: EngineStatus | null };
const Ctx = createContext<LiveCtx | null>(null);

export function LiveProvider({ children }: { children: ReactNode }) {
  const ref = useRef<LiveClient>();
  if (!ref.current) ref.current = new LiveClient();
  const [connected, setConnected] = useState(false);
  const [status, setStatus] = useState<EngineStatus | null>(null);
  const qc = useQueryClient();
  useEffect(() => {
    const c = ref.current!;
    c.onState = setConnected;
    // On reconnect refetch recent events so the feed has no gaps.
    c.onReconnect = () => {
      qc.invalidateQueries({ queryKey: ["feed-initial"] });
      qc.invalidateQueries({ queryKey: ["summary"] });
    };
    c.start();
    const off = c.on("status", (s: EngineStatus | null) =>
      // the server sends {"online": false} (or null) when no engine is running
      setStatus(s && s.device && s.online !== false ? { ...s, online: true, age_s: 0 } : null));
    return () => {
      off();
      c.stop();
    };
  }, [qc]);
  // mark the heartbeat stale after 10 s without one
  useEffect(() => {
    const t = window.setInterval(() => {
      setStatus((s) => (s && Date.now() / 1000 - s.ts > 10 ? { ...s, online: false } : s));
    }, 2000);
    return () => window.clearInterval(t);
  }, []);
  return <Ctx.Provider value={{ client: ref.current, connected, status }}>{children}</Ctx.Provider>;
}

export function useLive() {
  const c = useContext(Ctx);
  if (!c) throw new Error("useLive outside LiveProvider");
  return c;
}

export function useChannel<T = any>(channel: string | null, fn: (data: T) => void) {
  const { client } = useLive();
  const fnRef = useRef(fn);
  fnRef.current = fn;
  useEffect(() => {
    if (!channel) return;
    return client.on(channel, (d) => fnRef.current(d));
  }, [client, channel]);
}
