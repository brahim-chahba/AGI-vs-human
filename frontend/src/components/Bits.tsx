import type { ReactNode } from "react";
import type { Conn } from "../lib/socket";

export function AiTag({ className = "" }: { className?: string }) {
  return <span className={`rounded bg-draft/15 px-1.5 py-0.5 font-mono text-[0.7em] uppercase tracking-wider text-draft ${className}`}>IA</span>;
}

export function SourceBadge({ label }: { label: string }) {
  const tone = label === "IA en direct" ? "border-ok/50 text-ok" : label === "Simulation" ? "border-signal/60 text-signal" : "border-ink-3 text-ink-2";
  return <span className={`rounded-full border px-2.5 py-0.5 text-[0.8em] font-medium ${tone}`}>{label}</span>;
}

export function ConnBanner({ conn }: { conn: Conn }) {
  if (conn === "online" || conn === "connecting") return null;
  return (
    <div role="status" className="fixed inset-x-0 top-0 z-50 bg-bad px-4 py-2 text-center text-sm font-medium text-deep">
      {conn === "refused" ? "Accès refusé à cette partie." : "Connexion perdue — reconnexion en cours…"}
    </div>
  );
}

export function Panel({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`rounded-xl border border-line bg-panel/80 ${className}`}>{children}</div>;
}

export function Spinner() {
  return <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-ink-3 border-t-transparent align-middle" aria-hidden />;
}

export function Logo({ small = false }: { small?: boolean }) {
  return (
    <div className="flex items-center gap-2 select-none">
      <svg viewBox="0 0 32 32" className={small ? "h-6 w-6" : "h-9 w-9"} aria-hidden>
        <rect width="32" height="32" rx="6" fill="#10243d" />
        <rect x="6" y="6" width="9" height="9" fill="#2F80ED" />
        <rect x="17" y="6" width="9" height="9" fill="#FF8A1F" />
        <rect x="6" y="17" width="9" height="9" fill="#27C26C" />
        <rect x="17" y="17" width="9" height="9" fill="#9B5DE5" />
      </svg>
      <span className={`font-display font-black uppercase tracking-wide ${small ? "text-lg" : "text-2xl"}`}>Beyond Training</span>
    </div>
  );
}
