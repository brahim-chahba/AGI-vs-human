// Server clock offset (seconds): serverNow = Date.now()/1000 + offset.
let offset = 0;
let bestRtt = Infinity;
const listeners = new Set<() => void>();

export function serverNow(): number { return Date.now() / 1000 + offset; }
export function clockOffset(): number { return offset; }

export function seedFromView(serverTime: number): void {
  // Coarse estimate used until a round-trip sample is available.
  if (bestRtt === Infinity) { offset = serverTime - Date.now() / 1000; notify(); }
}

export function addSample(sentAt: number, receivedAt: number, serverTime: number): void {
  const rtt = receivedAt - sentAt;
  if (rtt < 0 || rtt > 5) return;
  // Keep the lowest-latency sample (NTP-style); refresh slowly so drift is followed.
  if (rtt <= bestRtt * 1.2) {
    bestRtt = Math.min(bestRtt, rtt);
    offset = serverTime + rtt / 2 - receivedAt;
    notify();
  }
}

export function resetClockQuality(): void { bestRtt = Infinity; }
export function onClock(fn: () => void): () => void { listeners.add(fn); return () => listeners.delete(fn); }
function notify() { listeners.forEach((f) => f()); }
