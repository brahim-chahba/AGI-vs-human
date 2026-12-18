import confetti from "canvas-confetti";
import { motion } from "motion/react";
import { useEffect } from "react";
import type { BoardRow, BoardSummary } from "../lib/types";
import { AiTag } from "../components/Bits";

const HEIGHTS = { 1: "46vh", 2: "34vh", 3: "26vh" } as const;

export function Podium({ board, step, ended, discussion, source }: { board: { rows: BoardRow[]; summary: BoardSummary }; step: number; ended: boolean; discussion?: string; source: string }) {
  const byRank = (k: number) => board.rows.filter((r) => r.rank === k);
  useEffect(() => {
    if (step === 3 && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      const end = Date.now() + 1800;
      const frame = () => {
        confetti({ particleCount: 6, angle: 60, spread: 70, origin: { x: 0, y: 0.7 }, colors: ["#2F80ED", "#FF8A1F", "#27C26C", "#9B5DE5", "#FFB547"] });
        confetti({ particleCount: 6, angle: 120, spread: 70, origin: { x: 1, y: 0.7 }, colors: ["#2F80ED", "#FF8A1F", "#27C26C", "#9B5DE5", "#FFB547"] });
        if (Date.now() < end) requestAnimationFrame(frame);
      };
      frame();
    }
  }, [step]);

  if (step >= 4 || ended) return <Summary summary={board.summary} discussion={ended ? discussion : undefined} source={source} />;
  const order: (1 | 2 | 3)[] = [2, 1, 3];
  const revealAt = { 3: 1, 2: 2, 1: 3 } as const;
  return (
    <div className="flex h-full flex-col items-center justify-end gap-[2vh] px-[6vw] pb-[4vh]">
      <h1 className="font-display text-[clamp(2.2rem,4.6vw,5.2rem)] font-black uppercase">{step === 0 ? "Le podium…" : "Podium"}</h1>
      <div className="flex w-full max-w-[70vw] items-end justify-center gap-[1.6vw]">
        {order.map((rank) => {
          const shown = step >= revealAt[rank];
          const who = byRank(rank);
          return (
            <div key={rank} className="flex flex-1 flex-col items-center gap-[1.4vh]">
              <div className="flex min-h-[10vh] flex-col items-center justify-end text-center">
                {shown &&
                  who.map((r) => (
                    <motion.div key={r.id} initial={{ opacity: 0, y: 30, scale: 0.8 }} animate={{ opacity: 1, y: 0, scale: 1 }} transition={{ type: "spring", stiffness: 140, damping: 14 }}>
                      <div className="flex items-center justify-center gap-2 font-display text-[clamp(1.4rem,2.8vw,3.2rem)] font-black leading-tight">
                        {r.name} {r.kind === "ai" && <AiTag className="text-[0.4em]" />}
                      </div>
                      <div className="tabular font-mono text-[clamp(1rem,1.6vw,1.8rem)] text-ink-2">{r.score} pts</div>
                    </motion.div>
                  ))}
              </div>
              <motion.div
                initial={{ height: 0 }}
                animate={{ height: shown ? HEIGHTS[rank] : "4vh" }}
                transition={{ duration: 0.7, ease: "easeOut" }}
                className={`flex w-full items-start justify-center rounded-t-xl pt-[1.4vh] ${rank === 1 ? "bg-signal text-deep" : "bg-panel text-ink"}`}
              >
                <span className="font-display text-[clamp(2.4rem,5vw,6rem)] font-black">{rank}</span>
              </motion.div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function Summary({ summary, discussion, source }: { summary: BoardSummary; discussion?: string; source: string }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-[3vh] px-[6vw]">
      <h1 className="font-display text-[clamp(2.4rem,5vw,6rem)] font-black uppercase">
        Humains <span className="text-signal">vs</span> IA
      </h1>
      <div className="grid w-full max-w-[76vw] grid-cols-[repeat(auto-fit,minmax(14vw,1fr))] gap-[1.4vw]">
        <Card title="Meilleur·e humain·e" value={summary.bestHuman ? `${summary.bestHuman.score}` : "—"} sub={summary.bestHuman ? `${summary.bestHuman.name} · ${summary.bestHuman.rank}e` : "aucun joueur"} accent />
        <Card title="Moyenne de la classe" value={summary.classAverage != null ? `${Math.round(summary.classAverage)}` : "—"} sub={`${summary.humans} joueurs`} />
        {summary.ais.map((a) => (
          <Card key={a.system} title={a.label} value={`${a.score}`} sub={`${a.rank}e · ${source}`} ai />
        ))}
      </div>
      <p className="max-w-[64vw] text-center text-[clamp(0.85rem,1.2vw,1.3rem)] text-ink-3">
        Score de jeu : bonnes réponses et rapidité, sur les {summary.questionsScored.length} questions notées. Ce n’est pas une mesure scientifique ; les résultats de recherche sont présentés séparément.
      </p>
      {discussion && <p className="max-w-[64vw] text-center font-display text-[clamp(1.4rem,2.6vw,3rem)] font-bold leading-tight text-draft">{discussion}</p>}
    </div>
  );
}

function Card({ title, value, sub, accent, ai }: { title: string; value: string; sub: string; accent?: boolean; ai?: boolean }) {
  return (
    <motion.div initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} className={`rounded-2xl p-[1.4vw] text-center ${accent ? "bg-signal text-deep" : ai ? "bg-draft/10 ring-1 ring-draft/40" : "bg-panel"}`}>
      <div className={`flex items-center justify-center gap-2 text-[clamp(0.85rem,1.2vw,1.3rem)] ${accent ? "text-deep/80" : "text-ink-2"}`}>
        {title} {ai && <AiTag />}
      </div>
      <div className="tabular font-display text-[clamp(2.2rem,4.4vw,5rem)] font-black leading-none">{value}</div>
      <div className={`text-[clamp(0.75rem,1vw,1.1rem)] ${accent ? "text-deep/80" : "text-ink-3"}`}>{sub}</div>
    </motion.div>
  );
}
