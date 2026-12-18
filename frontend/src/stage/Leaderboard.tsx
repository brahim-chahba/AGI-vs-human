import { motion } from "motion/react";
import type { BoardRow, BoardSummary } from "../lib/types";
import { AiTag } from "../components/Bits";

export function Leaderboard({ board, last }: { board: { rows: BoardRow[]; summary: BoardSummary }; last?: boolean }) {
  const rows = board.rows;
  return (
    <div className="flex h-full flex-col items-center gap-[2vh] px-[8vw] pb-[3vh] pt-[1vh]">
      <h1 className="font-display text-[clamp(2rem,4vw,4.6rem)] font-black uppercase">{last ? "Classement final avant le podium" : "Classement"}</h1>
      <ol className="flex w-full max-w-[70vw] flex-col gap-[0.9vh]">
        {rows.map((r, i) => {
          const sep = i > 0 && rows[i - 1].rank <= 8 && r.rank > 8;
          const up = r.prevRank != null && r.rank < r.prevRank;
          return (
            <motion.li
              key={r.id}
              layout
              initial={{ opacity: 0, x: -30 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ layout: { type: "spring", stiffness: 160, damping: 22 }, delay: i * 0.06 }}
              className={`flex items-center gap-[1.4vw] rounded-xl px-[1.4vw] py-[0.9vh] text-[clamp(1rem,1.9vw,2.1rem)] ${r.kind === "ai" ? "bg-draft/10 ring-1 ring-draft/40" : "bg-panel"} ${sep ? "mt-[1.6vh]" : ""}`}
            >
              <span className="tabular w-[2.4ch] font-display font-black text-signal">{r.rank}</span>
              <span className="flex min-w-0 flex-1 items-center gap-2 truncate font-semibold">
                {r.name} {r.kind === "ai" && <AiTag />}
                {up && <span className="text-[0.7em] text-ok" aria-label="progression">▲</span>}
              </span>
              {r.gained > 0 && (
                <motion.span initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.6 + i * 0.06 }} className="tabular font-mono text-[0.75em] text-ok">
                  +{r.gained}
                </motion.span>
              )}
              <span className="tabular w-[6ch] text-right font-mono font-medium">{r.score}</span>
            </motion.li>
          );
        })}
      </ol>
    </div>
  );
}
