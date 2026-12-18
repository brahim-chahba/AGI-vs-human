import { AnimatePresence, motion } from "motion/react";
import { useEffect, useRef } from "react";
import type { ScreenView } from "../lib/types";
import { sfx } from "../lib/sound";
import { serverNow } from "../lib/clock";
import { Logo, SourceBadge } from "../components/Bits";
import { Lobby } from "./Lobby";
import { Intro, QuestionScreen } from "./Question";
import { ResultsScreen } from "./Results";
import { Leaderboard } from "./Leaderboard";
import { Podium } from "./Podium";

export interface Progress { count: number; eligible: number; aiAnswered: number; aiTotal: number }

/** The projected game screen. Shared by the presenter PC (/host/:id) and the read-only projector (/show). */
export function Stage({ view, progress, agentReplay }: { view: ScreenView & { progress?: Progress }; progress?: Progress | null; agentReplay?: boolean }) {
  useStageSounds(view);
  const q = view.question;
  const prog = progress ?? view.progress ?? null;
  return (
    <div className="blueprint relative flex h-full w-full flex-col overflow-hidden">
      <header className="flex items-center justify-between gap-4 px-[2.2vw] pt-[1.6vh]">
        <Logo small />
        <div className="flex items-center gap-3 text-[clamp(0.8rem,1.1vw,1.1rem)] text-ink-2">
          {q && view.state !== "LOBBY" && view.state !== "PODIUM" && view.state !== "ENDED" && (
            <span className="font-mono">Question {q.index + 1} / {q.total}</span>
          )}
          <SourceBadge label={view.aiModeLabel} />
          {view.state !== "LOBBY" && <span className="hidden font-mono text-ink-3 md:inline">{view.joinUrl.replace(/^https?:\/\//, "").replace(/\/$/, "")}</span>}
        </div>
      </header>
      <main className="relative min-h-0 flex-1">
        {/* Crossfade (both layers are absolutely positioned). Not mode="wait": the next screen must never
            depend on the previous one's exit animation finishing, or the projector can stay on a stale screen. */}
        <AnimatePresence initial={false}>
          <motion.div
            key={`${view.state}-${q?.key ?? ""}`}
            className="absolute inset-0"
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -12 }}
            transition={{ duration: 0.28, ease: "easeOut" }}
          >
            {view.state === "LOBBY" && <Lobby view={view} />}
            {view.state === "QUESTION_INTRO" && q && <Intro q={q} />}
            {(view.state === "QUESTION_OPEN" || view.state === "QUESTION_CLOSED") && q && <QuestionScreen view={view} q={q} progress={prog} />}
            {view.state === "RESULTS" && view.results && <ResultsScreen view={view} res={view.results} agentReplay={agentReplay} />}
            {view.state === "LEADERBOARD" && view.leaderboard && <Leaderboard board={view.leaderboard} last={q?.key === "q4"} />}
            {(view.state === "PODIUM" || view.state === "ENDED") && view.leaderboard && (
              <Podium board={view.leaderboard} step={view.podium?.step ?? 4} ended={view.state === "ENDED"} discussion={view.discussion} source={view.aiModeLabel} />
            )}
          </motion.div>
        </AnimatePresence>
      </main>
    </div>
  );
}

function useStageSounds(view: ScreenView) {
  const prev = useRef<{ state: string; key?: string; step?: number }>({ state: "" });
  useEffect(() => {
    const p = prev.current;
    const key = view.question?.key;
    if (p.state && (p.state !== view.state || p.key !== key || p.step !== view.podium?.step)) {
      if (view.state === "QUESTION_OPEN") sfx.go();
      else if (view.state === "QUESTION_CLOSED") sfx.lock();
      else if (view.state === "RESULTS") sfx.reveal();
      else if (view.state === "PODIUM" && (view.podium?.step ?? 0) >= 3) sfx.fanfare();
    }
    prev.current = { state: view.state, key, step: view.podium?.step };
  }, [view.state, view.question?.key, view.podium?.step]);

  // Countdown ticks for the last five seconds.
  useEffect(() => {
    if (view.state !== "QUESTION_OPEN" || !view.question?.deadline) return;
    const deadline = view.question.deadline;
    let last = -1;
    const t = window.setInterval(() => {
      const left = Math.ceil(deadline - serverNow());
      if (left <= 5 && left >= 1 && left !== last) { last = left; sfx.tick(); }
    }, 100);
    return () => window.clearInterval(t);
  }, [view.state, view.question?.deadline]);
}
