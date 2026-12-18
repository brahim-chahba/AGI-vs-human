import { motion } from "motion/react";
import { useEffect, useState } from "react";
import type { AiResult, Results, ScreenView, StageResult, TraceEntry } from "../lib/types";
import { Grid } from "../components/Grid";
import { Mark } from "../components/Mark";
import { AiTag } from "../components/Bits";
import { fit, useViewport } from "./useViewport";

export const AI_STATUS: Record<string, string> = {
  answer: "", uncertain: "Infos insuffisantes", timeout: "Délai dépassé", provider_error: "Erreur du fournisseur",
  invalid_output: "Réponse invalide", unavailable: "Indisponible", late: "Hors délai", skipped: "Retirée",
  interrupted: "Interrompue", budget_exhausted: "Budget épuisé", cancelled: "Annulée", running: "En cours…", pending: "En attente",
};

const sec = (ms: number | null) => (ms == null ? "" : `${(ms / 1000).toFixed(1).replace(".", ",")} s`);

export function ResultsScreen({ view, res, agentReplay = true }: { view: ScreenView; res: Results; agentReplay?: boolean }) {
  if (res.stages && res.revision) return <RoundThree res={res} />;
  const agent = res.ais.find((a) => a.system === "agent");
  const showTrace = agentReplay && view.question?.key === "q4" && agent?.trace && agent.trace.length > 0;
  return (
    <div className="grid h-full grid-cols-[minmax(0,4fr)_minmax(0,6fr)] gap-[2.4vw] px-[2.2vw] pb-[2vh] pt-[1vh]">
      <CorrectPanel res={res} />
      <div className="flex min-h-0 flex-col gap-[1.4vh]">
        {showTrace ? (
          <>
            <Distribution res={res} compact />
            <AgentReplay ai={agent!} />
          </>
        ) : (
          <Distribution res={res} />
        )}
        <Footer res={res} />
      </div>
    </div>
  );
}

function CorrectPanel({ res }: { res: StageResult }) {
  const vp = useViewport();
  const steps = res.steps ?? [];
  const size = fit(vp, 0.36, Math.max(steps.length, 1) * 1.6, 0.34, 300);
  const correct = res.options.find((o) => o.letter === res.correct);
  return (
    <div className="flex min-h-0 flex-col justify-center gap-[2vh]">
      <div className="flex items-center gap-3">
        <span className="text-[clamp(0.9rem,1.3vw,1.4rem)] uppercase tracking-widest text-ink-3">Bonne réponse</span>
        {res.correct && <Mark letter={res.correct} className="h-[clamp(2rem,3.2vw,3.6rem)] w-[clamp(2rem,3.2vw,3.6rem)] text-[clamp(1.2rem,2vw,2.2rem)]" />}
        <span className="font-display text-[clamp(2rem,3.6vw,4rem)] font-black">{res.correct}</span>
      </div>
      {res.rule && <div className="font-display text-[clamp(1.4rem,2.6vw,3rem)] font-bold uppercase leading-tight text-ok">{res.rule}</div>}
      <div className="flex flex-wrap items-end gap-[1vw]">
        {steps.map((s, i) => (
          <motion.div key={i} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.25 + i * 0.45 }} className="flex items-center gap-[1vw]">
            {i > 0 && <span className="text-[clamp(1.2rem,2vw,2.2rem)] text-ink-3">→</span>}
            <div className="flex flex-col items-center gap-1">
              <Grid grid={s.grid} size={size} highlight={i === steps.length - 1 ? "ok" : null} />
              <span className="max-w-[16vw] text-center text-[clamp(0.7rem,0.95vw,1rem)] text-ink-2">{i === 0 ? "Grille de test" : s.label}</span>
            </div>
          </motion.div>
        ))}
        {steps.length === 0 && correct?.grid && <Grid grid={correct.grid} size={size} highlight="ok" />}
      </div>
    </div>
  );
}

function Distribution({ res, compact = false }: { res: StageResult; compact?: boolean }) {
  const vp = useViewport();
  const mini = fit(vp, 0.06, 1, compact ? 0.07 : 0.11, 110);
  const max = Math.max(1, ...Object.values(res.counts));
  return (
    <div className={`flex flex-col ${compact ? "gap-[0.8vh]" : "flex-1 justify-center gap-[1.6vh]"}`}>
      {res.options.map((o, i) => {
        const n = res.counts[o.letter] ?? 0;
        const isOk = o.letter === res.correct;
        const ais = res.ais.filter((a) => a.choice === o.letter && (a.status === "answer" || a.status === "uncertain" || a.status === "late"));
        return (
          <div key={o.letter} className={`flex items-center gap-[1vw] ${res.correct && !isOk ? "opacity-70" : ""}`}>
            <Mark letter={o.letter} className="h-[clamp(1.6rem,2.4vw,2.6rem)] w-[clamp(1.6rem,2.4vw,2.6rem)] shrink-0 text-[clamp(1rem,1.5vw,1.6rem)]" />
            <div className="shrink-0" style={{ width: mini }}>
              {o.grid ? <Grid grid={o.grid} size={mini} /> : <div className="text-center text-[clamp(0.6rem,0.8vw,0.85rem)] leading-tight text-ink-2">Infos insuffisantes</div>}
            </div>
            <div className="relative h-[clamp(1.8rem,3.4vh,3rem)] flex-1 rounded-md bg-line/60">
              <motion.div
                className={`absolute inset-y-0 left-0 rounded-md ${isOk ? "bg-ok" : "bg-ink-3/70"}`}
                initial={{ width: 0 }}
                animate={{ width: `${(n / max) * 100}%` }}
                transition={{ delay: 0.15 + i * 0.08, duration: 0.7, ease: "easeOut" }}
              />
              <span className="tabular absolute inset-y-0 left-3 flex items-center font-mono text-[clamp(0.95rem,1.5vw,1.6rem)] font-medium text-deep mix-blend-normal">
                <span className={n === 0 ? "text-ink-2" : isOk ? "text-deep" : "text-ink"}>{n}</span>
              </span>
              <div className="absolute inset-y-0 right-2 flex items-center gap-1.5">
                {ais.map((a) => (
                  <motion.span key={a.system} initial={{ opacity: 0, x: 10 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: 0.9 }} className="flex items-center gap-1 rounded bg-deep/85 px-2 py-0.5 text-[clamp(0.7rem,1vw,1.05rem)]">
                    <AiTag /> {a.label} <span className="font-mono text-ink-3">{sec(a.elapsedMs)}</span>
                  </motion.span>
                ))}
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function Footer({ res }: { res: StageResult }) {
  const missing = res.ais.filter((a) => !(a.status === "answer" || a.status === "uncertain" || a.status === "late"));
  const late = res.ais.filter((a) => a.status === "late");
  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-1 text-[clamp(0.8rem,1.15vw,1.25rem)] text-ink-2">
      <span className="tabular font-mono"><span className="text-ink">{res.responses}</span> / {res.eligible} réponses</span>
      {res.medianTimeMs != null && <span className="font-mono">médiane {sec(res.medianTimeMs)}</span>}
      {res.shortened && <span className="text-signal">Fenêtre raccourcie par le présentateur</span>}
      {missing.map((a) => (
        <span key={a.system}><AiTag /> {a.label} : {AI_STATUS[a.status] ?? a.status}</span>
      ))}
      {late.map((a) => (
        <span key={a.system} className="text-ink-3">{a.label} a répondu après la fin du chrono (0 point)</span>
      ))}
    </div>
  );
}

function programText(p: unknown): string {
  if (!Array.isArray(p)) return JSON.stringify(p);
  return p.map((s) => (typeof s === "string" ? s : `si ${(s as { if: string }).if} …`)).join(" → ");
}

/** Replays the agent's recorded tool calls in order (real trace, never invented). */
export function AgentReplay({ ai }: { ai: AiResult }) {
  const trace: TraceEntry[] = ai.trace ?? [];
  const [shown, setShown] = useState(0);
  useEffect(() => {
    setShown(0);
    const t = window.setInterval(() => setShown((n) => (n >= trace.length ? n : n + 1)), 900);
    return () => window.clearInterval(t);
  }, [trace]);
  return (
    <div className="flex min-h-0 flex-1 flex-col rounded-xl border border-draft/40 bg-deep/60 p-[1vw]">
      <div className="mb-2 flex items-center gap-2 text-[clamp(0.9rem,1.3vw,1.4rem)] font-semibold">
        <AiTag /> Le raisonnement de l’agent <span className="font-normal text-ink-3">— appels réels à son outil de vérification ({ai.sourceLabel})</span>
      </div>
      <ol className="flex min-h-0 flex-1 flex-col gap-1.5 overflow-hidden font-mono text-[clamp(0.75rem,1.05vw,1.15rem)]">
        {trace.slice(0, shown).map((e, i) => (
          <motion.li key={i} initial={{ opacity: 0, x: -8 }} animate={{ opacity: 1, x: 0 }} className="flex items-baseline gap-2">
            <span className="w-[5ch] shrink-0 text-right text-ink-3">{(e.tMs / 1000).toFixed(1)}s</span>
            {e.program !== undefined ? (
              <span>
                <span className="text-draft">vérifier</span> {programText(e.program)}{" "}
                {e.status === "ok" ? (
                  <span className={e.allMatch ? "text-ok" : "text-bad"}>
                    {e.compatible}/{e.checked} exemples {e.allMatch ? "✓" : "✗"}
                  </span>
                ) : (
                  <span className="text-bad">refusé ({e.error})</span>
                )}
              </span>
            ) : e.kind === "final" ? (
              <span className="text-signal">réponse finale</span>
            ) : e.kind === "model_call" ? (
              <span className="text-ink-2">réflexion du modèle {e.latencyMs ? `(${sec(e.latencyMs)})` : ""}</span>
            ) : (
              <span className="text-ink-2">{e.kind ?? e.status}</span>
            )}
          </motion.li>
        ))}
      </ol>
    </div>
  );
}

function RoundThree({ res }: { res: Results }) {
  const vp = useViewport();
  const size = fit(vp, 0.26, 1, 0.22, 200);
  const rev = res.revision!;
  const stages = res.stages!;
  const pct = (n: number, d: number) => (d ? `${Math.round((100 * n) / d)} %` : "—");
  return (
    <div className="flex h-full flex-col gap-[1.6vh] px-[2.2vw] pb-[2vh] pt-[1vh]">
      <h1 className="font-display text-[clamp(1.6rem,2.8vw,3.2rem)] font-black uppercase leading-none">{res.roundLabel} — les trois étapes</h1>
      <div className="grid min-h-0 flex-1 grid-cols-3 gap-[1.6vw]">
        {stages.map((st, i) => {
          const max = Math.max(1, ...Object.values(st.counts));
          const corr = st.options.find((o) => o.letter === st.correct);
          return (
            <motion.div key={st.key} initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: i * 0.5 }} className="flex min-h-0 flex-col gap-[1vh] rounded-xl border border-line bg-panel/70 p-[1vw]">
              <div className="text-[clamp(0.8rem,1.1vw,1.2rem)] uppercase tracking-widest text-ink-3">Étape {i + 1}</div>
              <div className="font-display text-[clamp(1.2rem,2vw,2.2rem)] font-bold uppercase">{st.phaseLabel}</div>
              <div className="flex flex-col gap-1">
                {st.options.map((o) => {
                  const n = st.counts[o.letter] ?? 0;
                  const ok = o.letter === st.correct;
                  return (
                    <div key={o.letter} className="flex items-center gap-2">
                      <Mark letter={o.letter} className="h-6 w-6 shrink-0 text-sm" />
                      <div className="relative h-6 flex-1 rounded bg-line/60">
                        <motion.div className={`absolute inset-y-0 left-0 rounded ${ok ? "bg-ok" : o.kind !== "grid" ? "bg-signal/80" : "bg-ink-3/70"}`} initial={{ width: 0 }} animate={{ width: `${(n / max) * 100}%` }} transition={{ delay: 0.3 + i * 0.5, duration: 0.6 }} />
                        <span className="tabular absolute inset-y-0 left-2 flex items-center font-mono text-sm">{n}</span>
                      </div>
                      <span className="w-[9ch] truncate text-xs text-ink-3">{o.kind === "grid" ? "" : "insuffisant"}</span>
                    </div>
                  );
                })}
              </div>
              <div className="flex flex-1 items-center justify-center">
                {corr?.grid ? <Grid grid={corr.grid} size={size} highlight="ok" /> : <div className="text-center text-[clamp(0.9rem,1.3vw,1.4rem)] text-signal">Deux règles restaient possibles : non notée</div>}
              </div>
              <div className="flex flex-wrap gap-x-3 text-[clamp(0.7rem,0.95vw,1rem)] text-ink-2">
                {st.ais.map((a) => (
                  <span key={a.system}>{a.label} : {a.choice ? <b className={a.correct ? "text-ok" : a.correct === false ? "text-bad" : "text-ink"}>{a.choice}</b> : AI_STATUS[a.status] ?? a.status}</span>
                ))}
              </div>
            </motion.div>
          );
        })}
      </div>
      <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 1.8 }} className="grid grid-cols-4 gap-[1.2vw] text-center">
        <Stat label="ont reconnu l’ambiguïté" value={pct(rev.initialInsufficient, rev.initialResponses)} sub={`${rev.initialInsufficient} / ${rev.initialResponses}`} />
        <Stat label="ont changé d’avis après l’indice" value={pct(rev.changed, rev.paired)} sub={`${rev.changed} / ${rev.paired}`} />
        <Stat label="Accord avec la règle cible avant → après l’indice" value={`${pct(rev.targetBefore, rev.paired)} → ${pct(rev.targetAfter, rev.paired)}`} sub={`n = ${rev.paired}`} />
        <Stat label="ont réussi le transfert" value={pct(stages[2]?.counts[stages[2]?.correct ?? ""] ?? 0, stages[2]?.responses ?? 0)} sub={`${stages[2]?.counts[stages[2]?.correct ?? ""] ?? 0} / ${stages[2]?.responses ?? 0}`} />
      </motion.div>
    </div>
  );
}

function Stat({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="rounded-xl bg-panel/80 px-3 py-[1vh]">
      <div className="tabular font-display text-[clamp(1.6rem,3vw,3.4rem)] font-black text-signal">{value}</div>
      <div className="text-[clamp(0.75rem,1vw,1.1rem)] text-ink-2">{label}</div>
      <div className="font-mono text-[clamp(0.7rem,0.9vw,0.95rem)] text-ink-3">{sub}</div>
    </div>
  );
}
