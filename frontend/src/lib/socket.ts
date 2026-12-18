import { useEffect, useRef, useState, useCallback } from "react";
import { io, type Socket } from "socket.io-client";
import { addSample, seedFromView, resetClockQuality } from "./clock";
import type { AnyView } from "./types";

export type Conn = "connecting" | "online" | "offline" | "refused";

interface Envelope { revision?: number; serverTime?: number; view?: AnyView; [k: string]: unknown }

/** One realtime connection. The server owns state: snapshots replace the view, newer revisions win. */
export function useGame<V extends AnyView>(role: "screen" | "host" | "player", code: string | null, onEvent?: (name: string, data: Envelope) => void) {
  const [view, setView] = useState<V | null>(null);
  const [conn, setConn] = useState<Conn>("connecting");
  const sockRef = useRef<Socket | null>(null);
  const revRef = useRef(-1);
  const evRef = useRef(onEvent);
  evRef.current = onEvent;

  const apply = useCallback((env: Envelope | null | undefined) => {
    if (!env?.view) return;
    const r = env.view.revision;
    if (r < revRef.current) return; // stale snapshot (out-of-order delivery)
    revRef.current = r;
    seedFromView(env.view.serverTime);
    setView(env.view as V);
  }, []);

  useEffect(() => {
    if (!code) return;
    revRef.current = -1;
    const s = io({ path: "/ws/socket.io", auth: { role, code }, transports: ["websocket", "polling"], reconnectionDelay: 500, reconnectionDelayMax: 4000, withCredentials: true });
    sockRef.current = s;
    let timer: number | undefined;
    const sync = async () => {
      for (let i = 0; i < 5; i++) {
        const t0 = Date.now() / 1000;
        try {
          const res = (await s.timeout(3000).emitWithAck("clock", {})) as { serverTime: number };
          addSample(t0, Date.now() / 1000, res.serverTime);
        } catch { /* ignore one lost sample */ }
      }
    };
    s.on("connect", () => {
      setConn("online");
      resetClockQuality();
      void sync();
      window.clearInterval(timer);
      timer = window.setInterval(() => void sync(), 30000);
    });
    s.on("disconnect", () => setConn("offline"));
    s.on("connect_error", (err: Error) => {
      // A refused handshake (bad cookie, unknown game) is not a network problem.
      setConn(s.active ? "offline" : "refused");
      if (!s.active) evRef.current?.("refused", { message: err.message });
    });
    s.on("snapshot", (env: Envelope) => apply(env));
    s.onAny((name: string, data: Envelope) => {
      if (name !== "snapshot") evRef.current?.(name, data);
    });
    return () => {
      window.clearInterval(timer);
      s.removeAllListeners();
      s.disconnect();
      sockRef.current = null;
    };
  }, [role, code, apply]);

  const call = useCallback(async <T,>(event: string, data: unknown, timeoutMs = 6000): Promise<T> => {
    const s = sockRef.current;
    if (!s || !s.connected) throw new Error("offline");
    return (await s.timeout(timeoutMs).emitWithAck(event, data)) as T;
  }, []);

  const resync = useCallback(async () => {
    try { apply(await call<Envelope>("resync", {})); } catch { /* next snapshot will fix it */ }
  }, [call, apply]);

  return { view, setView, conn, call, resync, apply };
}
