import { useEffect, useState } from "react";
import { serverNow } from "../lib/clock";

export function useNow(intervalMs = 100): number {
  const [now, setNow] = useState(serverNow());
  useEffect(() => {
    const t = window.setInterval(() => setNow(serverNow()), intervalMs);
    return () => window.clearInterval(t);
  }, [intervalMs]);
  return now;
}

/** Remaining seconds against the server deadline (clock-offset corrected). */
export function remaining(deadline: number | null | undefined, now: number): number {
  if (!deadline) return 0;
  return Math.max(0, deadline - now);
}

export function TimerBar({ openedAt, deadline, closed, big = false }: { openedAt: number | null; deadline: number | null; closed?: boolean; big?: boolean }) {
  const now = useNow(100);
  const total = openedAt && deadline ? deadline - openedAt : 1;
  const left = closed ? 0 : remaining(deadline, now);
  const frac = Math.max(0, Math.min(1, left / total));
  const urgent = left <= 5 && !closed;
  return (
    <div className="flex w-full items-center gap-3" role="timer" aria-live="off" aria-label={`${Math.ceil(left)} secondes restantes`}>
      <div className={`relative flex-1 overflow-hidden rounded-full bg-line ${big ? "h-4" : "h-2.5"}`}>
        <div className={`absolute inset-y-0 left-0 rounded-full transition-[width] duration-100 ease-linear ${urgent ? "bg-bad" : "bg-signal"}`} style={{ width: `${frac * 100}%` }} />
      </div>
      <span className={`tabular font-mono ${big ? "w-[3ch] text-[clamp(1.6rem,3vw,3rem)]" : "w-[2.5ch] text-lg"} text-right ${urgent ? "text-bad" : "text-ink"}`}>{Math.ceil(left)}</span>
    </div>
  );
}
