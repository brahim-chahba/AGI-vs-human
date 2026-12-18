import { motion } from "motion/react";
import type { Example, Option, PublicQuestion, ScreenView } from "../lib/types";
import { Grid, Legend } from "../components/Grid";
import { Mark } from "../components/Mark";
import { TimerBar, useNow } from "../components/Timer";
import { fit, useViewport } from "./useViewport";
import type { Progress } from "./Stage";

export function Intro({ q }: { q: PublicQuestion }) {
  const now = useNow(100);
  const cd = q.countdownUntil ? Math.ceil(q.countdownUntil - now) : null;
  return (
    <div className="flex h-full flex-col items-center justify-center gap-[3vh] px-[6vw] text-center">
      <motion.div initial={{ scale: 0.9, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} className="font-display text-[clamp(2.8rem,7vw,8rem)] font-black uppercase leading-[0.9]">
        {q.roundLabel}
      </motion.div>
      {q.phaseLabel && <div className="rounded-full bg-signal px-5 py-1.5 text-[clamp(1rem,1.8vw,1.9rem)] font-semibold text-deep">{q.phaseLabel}</div>}
      <p className="max-w-[70vw] text-[clamp(1.2rem,2.3vw,2.6rem)] leading-snug text-ink-2">{q.instruction}</p>
      <div className="flex gap-6 text-[clamp(0.9rem,1.3vw,1.4rem)] text-ink-3">
        <span>{q.windowS} secondes</span>
        <span>{q.scored ? "Points : 500 à 1000 selon la rapidité" : "Étape non notée"}</span>
        {q.confidence && <span>Confiance demandée</span>}
      </div>
      <div className="h-[18vh]">
        {cd !== null && cd > 0 && (
          <motion.div key={cd} initial={{ scale: 1.6, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} className="tabular font-display text-[clamp(5rem,14vw,16rem)] font-black leading-none text-signal">
            {cd}
          </motion.div>
        )}
      </div>
    </div>
  );
}

export function ExampleRow({ examples, test, size, testLabel = "Test" }: { examples: Example[]; test: number[][]; size: number; testLabel?: string }) {
  return (
    <div className="flex items-center justify-center gap-[1.6vw]">
      {examples.map((ex, i) => (
        <div key={i} className={`relative flex items-center gap-[0.6vw] rounded-xl border p-[0.7vw] ${ex.new ? "border-signal bg-signal/10" : "border-line bg-panel/60"}`}>
          <span className="absolute -top-[1.2em] left-2 text-[clamp(0.7rem,0.95vw,1rem)] font-medium uppercase tracking-wider text-ink-3">
            {ex.new ? <span className="text-signal">Nouvel exemple</span> : `Exemple ${i + 1}`}
            {ex.skill && <span className="ml-2 text-draft">compétence {ex.skill}</span>}
          </span>
          <Grid grid={ex.input} size={size} />
          <span className="text-[clamp(1rem,2vw,2rem)] text-ink-3" aria-hidden>→</span>
          <Grid grid={ex.output} size={size} />
        </div>
      ))}
      <div className="relative flex items-center gap-[0.6vw] rounded-xl border-2 border-draft/70 bg-draft/10 p-[0.7vw]">
        <span className="absolute -top-[1.2em] left-2 text-[clamp(0.7rem,0.95vw,1rem)] font-semibold uppercase tracking-wider text-draft">{testLabel}</span>
        <Grid grid={test} size={size} />
        <span className="flex items-center justify-center font-display font-black text-draft" style={{ width: size * 0.6, fontSize: size * 0.5 }} aria-hidden>?</span>
      </div>
    </div>
  );
}

export function OptionTile({ opt, size, dim, highlight, children }: { opt: Option; size: number; dim?: boolean; highlight?: "ok" | "bad" | null; children?: React.ReactNode }) {
  const ring = highlight === "ok" ? "border-ok bg-ok/10" : highlight === "bad" ? "border-bad/60" : "border-line bg-panel/70";
  return (
    <div className={`relative flex flex-col items-center gap-[0.8vh] rounded-2xl border-2 p-[0.9vw] transition-opacity ${ring} ${dim ? "opacity-35" : ""}`}>
      <div className="flex w-full items-center gap-2">
        <Mark letter={opt.letter} className="h-[clamp(1.6rem,2.6vw,2.8rem)] w-[clamp(1.6rem,2.6vw,2.8rem)] text-[clamp(1rem,1.6vw,1.8rem)]" />
        <span className="font-display text-[clamp(1.3rem,2.2vw,2.4rem)] font-black">{opt.letter}</span>
        {children}
      </div>
      {opt.kind === "grid" && opt.grid ? (
        <Grid grid={opt.grid} size={size} />
      ) : (
        <div className="flex items-center justify-center rounded-lg border-2 border-dashed border-ink-3 p-3 text-center text-[clamp(0.9rem,1.5vw,1.6rem)] font-semibold leading-tight text-ink-2" style={{ width: size, height: size }}>
          Informations insuffisantes
        </div>
      )}
    </div>
  );
}

export function QuestionScreen({ view, q, progress }: { view: ScreenView; q: PublicQuestion; progress: Progress | null }) {
  const vp = useViewport();
  const examples = q.examples ?? [];
  const exSize = fit(vp, 0.86, examples.length * 2 + 1.7 + examples.length * 0.35, 0.25, 260);
  const optSize = fit(vp, 0.86, 4 * 1.25, 0.25, 260);
  const closed = view.state === "QUESTION_CLOSED";
  const hidden = closed && (q.key === "q3a" || q.key === "q3b");
  return (
    <div className="flex h-full flex-col gap-[1.6vh] px-[2.2vw] pb-[1.6vh] pt-[1vh]">
      <div className="flex items-end justify-between gap-6">
        <div className="min-w-0">
          <div className="flex items-center gap-3">
            <h1 className="font-display text-[clamp(1.6rem,2.8vw,3.2rem)] font-black uppercase leading-none">{q.roundLabel}</h1>
            {q.phaseLabel && <span className="rounded-full bg-signal px-3 py-0.5 text-[clamp(0.8rem,1.2vw,1.3rem)] font-semibold text-deep">{q.phaseLabel}</span>}
            {!q.scored && <span className="rounded-full border border-ink-3 px-3 py-0.5 text-[clamp(0.75rem,1vw,1.1rem)] text-ink-2">non notée</span>}
          </div>
          <p className="mt-1 text-[clamp(1rem,1.55vw,1.8rem)] text-ink-2">{q.instruction}</p>
        </div>
        <div className="w-[30vw] shrink-0">
          <TimerBar openedAt={q.openedAt} deadline={q.deadline} closed={closed} big />
        </div>
      </div>
      <div className="flex flex-1 items-center justify-center pt-[1.4vh]">
        {q.test && <ExampleRow examples={examples} test={q.test} size={exSize} />}
      </div>
      <div className="grid grid-cols-4 gap-[1.2vw]">
        {(q.options ?? []).map((o) => (
          <OptionTile key={o.letter} opt={o} size={optSize} />
        ))}
      </div>
      <div className="flex items-center justify-between pr-[18vw] text-[clamp(0.85rem,1.25vw,1.4rem)]">
        <div className="flex items-center gap-6">
          {progress && (
            <span className="tabular font-mono">
              <span className="text-signal">{progress.count}</span> / {progress.eligible} réponses
            </span>
          )}
          {progress && progress.aiTotal > 0 && (
            <span className="tabular font-mono text-ink-2">
              IA : {progress.aiAnswered} / {progress.aiTotal} ont répondu <span className="text-ink-3">(choix cachés)</span>
            </span>
          )}
        </div>
        <Legend className="text-[clamp(0.75rem,1vw,1.1rem)]" />
      </div>
      {closed && (
        <motion.div initial={{ opacity: 0, scale: 0.9 }} animate={{ opacity: 1, scale: 1 }} className="pointer-events-none absolute left-1/2 top-[42%] -translate-x-1/2 -translate-y-1/2 rounded-2xl bg-deep/90 px-[3vw] py-[2vh] text-center shadow-2xl ring-2 ring-signal">
          <div className="font-display text-[clamp(2rem,4.5vw,5rem)] font-black uppercase text-signal">{q.shortened ? "Réponses verrouillées" : "Temps écoulé !"}</div>
          {hidden && <div className="mt-1 text-[clamp(1rem,1.6vw,1.8rem)] text-ink-2">Les réponses seront révélées après l’étape 3.</div>}
        </motion.div>
      )}
    </div>
  );
}
