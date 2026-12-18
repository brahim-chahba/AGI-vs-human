import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError, newRequestId } from "../lib/api";
import { useGame } from "../lib/socket";
import type { HostView } from "../lib/types";
import { isMuted, toggleMute } from "../lib/sound";
import { serverNow } from "../lib/clock";
import { Stage, type Progress } from "../stage/Stage";
import { AI_STATUS } from "../stage/Results";
import { ConnBanner, Spinner } from "../components/Bits";

const NEXT_LABEL: Record<string, string> = {
  start: "Démarrer", open: "Lancer le chrono", results: "Résultats", leaderboard: "Classement",
  next_question: "Question suivante", podium_next: "Révéler", end: "Terminer",
};

export default function HostGame() {
  const { gameId = "" } = useParams();
  const [code, setCode] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api<HostView>(`/api/sessions/${gameId}`)
      .then((v) => setCode(v.code))
      .catch((e) => setErr(e instanceof ApiError && e.status === 401 ? "Connectez-vous d’abord sur /host." : e instanceof Error ? e.message : "Erreur"));
  }, [gameId]);
  if (err) return <div className="flex h-full flex-col items-center justify-center gap-3"><p className="text-bad">{err}</p><Link className="underline" to="/host">Retour</Link></div>;
  if (!code) return <div className="flex h-full items-center justify-center"><Spinner /></div>;
  return <HostScreen gameId={gameId} code={code} />;
}

function HostScreen({ gameId, code }: { gameId: string; code: string }) {
  const [progress, setProgress] = useState<Progress | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [panel, setPanel] = useState(false);
  const [cue, setCue] = useState(false);
  const [replay, setReplay] = useState(true);
  const [muted, setMuted] = useState(isMuted());
  const busy = useRef(false);
  const { view, setView, conn, resync } = useGame<HostView>("host", code, (name, data) => {
    if (name === "submission_count") setProgress(data as unknown as Progress);
    if (name === "participant_count") setView((v) => (v ? { ...v, players: { count: data.count as number, names: data.names as string[] } } : v));
    if (name === "host_ai") {
      const d = data as unknown as { system: string; status: string };
      setView((v) => (v ? { ...v, host: { ...v.host, aiJobs: v.host.aiJobs.map((j) => (j.system === d.system ? { ...j, status: d.status } : j)) } } : v));
    }
  });
  useEffect(() => { setProgress(null); }, [view?.question?.key, view?.state]);

  const act = useCallback(
    async (action: string, params: Record<string, unknown> = {}) => {
      if (!view || busy.current) return;
      busy.current = true;
      try {
        const r = await api<{ view: HostView }>(`/api/sessions/${gameId}/actions`, { body: { action, expectedRevision: view.revision, requestId: newRequestId(), params } });
        if (r.view) setView((v) => (v && v.revision > r.view.revision ? v : r.view));
      } catch (e) {
        if (e instanceof ApiError && e.code === "stale") { await resync(); setToast("Écran resynchronisé"); }
        else setToast(e instanceof Error ? e.message : "Erreur");
      } finally {
        busy.current = false;
      }
    },
    [view, gameId, setView, resync],
  );

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 3000);
    return () => window.clearTimeout(t);
  }, [toast]);

  // Keyboard: Space / → next, L lock, F fullscreen, M mute, P players, C cue, R agent replay.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.closest("input, textarea, select")) return;
      if (e.key === " " || e.key === "ArrowRight" || e.key === "PageDown") { e.preventDefault(); void act("advance"); }
      else if (e.key === "l" || e.key === "L") void act("lock");
      else if (e.key === "f" || e.key === "F") { if (document.fullscreenElement) void document.exitFullscreen(); else void document.documentElement.requestFullscreen().catch(() => undefined); }
      else if (e.key === "m" || e.key === "M") setMuted(toggleMute());
      else if (e.key === "p" || e.key === "P") setPanel((x) => !x);
      else if (e.key === "c" || e.key === "C") setCue((x) => !x);
      else if (e.key === "r" || e.key === "R") setReplay((x) => !x);
      else if (e.key === "Escape") setPanel(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [act]);

  if (!view) return <div className="flex h-full items-center justify-center"><Spinner /></div>;
  const h = view.host;
  const nextLabel = h.next ? (h.next === "next_question" && view.question?.key === "q4" && view.state === "LEADERBOARD" ? "Podium" : NEXT_LABEL[h.next]) : null;

  return (
    <div className="relative h-full w-full">
      <ConnBanner conn={conn} />
      <Stage view={view} progress={progress} agentReplay={replay} />

      {/* Slim control bar: deliberately small, it is projected with the game. */}
      <div className="absolute bottom-2 right-2 z-40 flex items-center gap-1.5 rounded-xl bg-deep/85 p-1.5 text-sm shadow-xl ring-1 ring-line backdrop-blur">
        {h.aiJobs.length > 0 && (view.state === "QUESTION_OPEN" || view.state === "QUESTION_CLOSED") && (
          <span className="flex gap-1 px-1 font-mono text-xs text-ink-3" title="Statut des IA (choix cachés)">
            {h.aiJobs.map((j) => (
              <span key={j.system} className={j.status === "running" ? "text-signal" : j.status === "answer" || j.status === "uncertain" ? "text-ok" : "text-ink-3"}>
                {j.system.slice(0, 3)}:{j.status === "answer" || j.status === "uncertain" ? "✓" : j.status === "running" ? "…" : AI_STATUS[j.status] ? "✗" : "–"}
              </span>
            ))}
          </span>
        )}
        {h.canLock && <button onClick={() => void act("lock")} className="rounded-lg border border-signal px-2.5 py-1 text-signal" title="L">Verrouiller</button>}
        {nextLabel && <button onClick={() => void act("advance")} className="rounded-lg bg-signal px-3 py-1 font-semibold text-deep" title="Espace">{nextLabel} ▸</button>}
        <button onClick={() => setPanel((x) => !x)} className="rounded-lg px-2 py-1 text-ink-2 hover:text-ink" title="P" aria-label="Panneau de contrôle">☰</button>
        <button onClick={() => setMuted(toggleMute())} className="rounded-lg px-2 py-1 text-ink-2" title="M" aria-label={muted ? "Activer le son" : "Couper le son"}><SpeakerIcon muted={muted} /></button>
      </div>

      {cue && <div className="absolute bottom-14 right-2 z-40 max-w-md rounded-lg bg-deep/90 px-3 py-2 text-sm text-ink-2 ring-1 ring-line">{h.cue}</div>}
      {toast && <div role="status" className="absolute left-1/2 top-3 z-50 -translate-x-1/2 rounded-lg bg-panel px-4 py-2 text-sm ring-1 ring-line">{toast}</div>}

      {panel && (
        <aside className="absolute inset-y-0 right-0 z-50 flex w-[min(420px,90vw)] flex-col gap-4 overflow-y-auto bg-deep/95 p-4 text-sm ring-1 ring-line">
          <div className="flex items-center justify-between">
            <h2 className="font-display text-xl font-black uppercase">Contrôles · {view.code}</h2>
            <button onClick={() => setPanel(false)} aria-label="Fermer">✕</button>
          </div>
          <p className="text-ink-3">Raccourcis : Espace suivant · L verrouiller · F plein écran · M son · C repères · R raisonnement de l’agent · P ce panneau</p>
          <div className="flex flex-wrap gap-2">
            {h.canSkip && <button className="rounded-lg border border-line px-3 py-1.5" onClick={() => { if (confirm("Passer cette question ? Elle sera exclue des scores.")) void act("skip_question"); }}>Passer la question</button>}
            <button className="rounded-lg border border-line px-3 py-1.5" onClick={() => void act("start_clock")}>Démarrer le minuteur 12 min</button>
            <Link className="rounded-lg border border-line px-3 py-1.5" to={`/host/review/${gameId}`} target="_blank">Revue &amp; exports</Link>
            <button className="rounded-lg border border-bad px-3 py-1.5 text-bad" onClick={() => { if (confirm("Terminer la partie maintenant ?")) void act("end"); }}>Terminer</button>
          </div>
          <SessionClock startedAt={view.clock.startedAt} duration={view.clock.durationS} />
          <section>
            <h3 className="mb-1 uppercase tracking-widest text-ink-3">IA</h3>
            {view.ais.map((a) => (
              <div key={a.system} className="flex items-center justify-between py-1">
                <span>{a.label} <span className="text-ink-3">({a.sourceLabel})</span></span>
                {a.skipped ? <span className="text-ink-3">retirée</span> : (
                  <button className="rounded border border-line px-2 py-0.5 text-xs" onClick={() => { if (confirm(`Retirer ${a.label} pour la suite ?`)) void act("skip_system", { system: a.system }); }}>Retirer</button>
                )}
              </div>
            ))}
            {h.budget && <p className="mt-1 font-mono text-xs text-ink-3">Requêtes : {h.budget.requests_used} / {h.budget.max_requests ?? "∞"}{h.budget.cost_used != null ? ` · coût ${h.budget.cost_used.toFixed(2)}` : ""}</p>}
          </section>
          <section>
            <h3 className="mb-1 uppercase tracking-widest text-ink-3">Joueurs ({h.players.filter((p) => p.active).length})</h3>
            <ul className="flex flex-col gap-1">
              {h.players.map((p) => (
                <li key={p.id} className={`flex items-center justify-between gap-2 ${p.active ? "" : "opacity-40 line-through"}`}>
                  <span>{p.name} <span className="font-mono text-xs text-ink-3">{p.pseudonym}</span></span>
                  {p.active && (
                    <span className="flex gap-1">
                      <button className="rounded border border-line px-2 py-0.5 text-xs" onClick={() => { const n = prompt("Nouveau pseudo", p.name); if (n) void act("rename", { playerId: p.id, name: n }); }}>Renommer</button>
                      <button className="rounded border border-bad/60 px-2 py-0.5 text-xs text-bad" onClick={() => { if (confirm(`Retirer ${p.name} ?`)) void act("kick", { playerId: p.id }); }}>Retirer</button>
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </section>
        </aside>
      )}
    </div>
  );
}

function SessionClock({ startedAt, duration }: { startedAt: number | null; duration: number }) {
  const [, force] = useState(0);
  useEffect(() => { const t = window.setInterval(() => force((x) => x + 1), 1000); return () => window.clearInterval(t); }, []);
  if (!startedAt) return null;
  const left = Math.round(duration - (serverNow() - startedAt));
  const m = Math.floor(Math.abs(left) / 60);
  const s = Math.abs(left) % 60;
  return <p className={`font-mono ${left < 0 ? "text-bad" : "text-ink-2"}`}>Temps restant prévu : {left < 0 ? "-" : ""}{m}:{String(s).padStart(2, "0")}</p>;
}

function SpeakerIcon({ muted }: { muted: boolean }) {
  return (
    <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
      <path d="M4 9h4l5-4v14l-5-4H4z" fill="currentColor" stroke="none" />
      {muted ? <path d="M17 9l5 5M22 9l-5 5" /> : <path d="M17 8a5 5 0 0 1 0 8M19.5 5.5a9 9 0 0 1 0 13" />}
    </svg>
  );
}
