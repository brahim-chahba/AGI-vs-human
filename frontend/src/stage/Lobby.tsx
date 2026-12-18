import { AnimatePresence, motion } from "motion/react";
import type { ScreenView } from "../lib/types";
import { AiTag } from "../components/Bits";

export function Lobby({ view }: { view: ScreenView }) {
  const shortUrl = view.joinUrl.replace(/^https?:\/\//, "").replace(/\/$/, "");
  return (
    <div className="grid h-full grid-cols-[minmax(0,5fr)_minmax(0,6fr)] gap-[3vw] px-[4vw] py-[3vh]">
      <section className="flex min-h-0 flex-col items-center justify-center gap-[2.5vh]">
        <h1 className="text-center font-display text-[clamp(2.4rem,5.4vw,6rem)] font-black uppercase leading-[0.9]">
          Humains <span className="text-signal">vs</span> IA
        </h1>
        <div className="rounded-2xl bg-white p-[1.2vw] shadow-2xl">
          <img src={`/api/rooms/${view.code}/qr.svg`} alt={`QR code pour rejoindre : ${shortUrl}`} className="block h-[min(42vh,30vw)] w-[min(42vh,30vw)]" />
        </div>
        <div className="text-center">
          <div className="text-[clamp(0.9rem,1.3vw,1.3rem)] text-ink-2">Scannez ou ouvrez</div>
          <div className="font-mono text-[clamp(1.4rem,2.8vw,3rem)] font-medium text-draft">{shortUrl}</div>
          <div className="mt-1 text-[clamp(0.8rem,1.1vw,1.1rem)] text-ink-3">Un pseudo suffit. Aucun compte, aucun e-mail.</div>
        </div>
      </section>
      <section className="flex min-h-0 flex-col gap-[2.5vh] py-[2vh]">
        <div className="flex items-baseline justify-between">
          <h2 className="font-display text-[clamp(1.6rem,3vw,3.2rem)] font-black uppercase">Joueurs</h2>
          <motion.span key={view.players.count} initial={{ scale: 1.3 }} animate={{ scale: 1 }} className="tabular font-display text-[clamp(2.4rem,5vw,5.6rem)] font-black text-signal">
            {view.players.count}
          </motion.span>
        </div>
        <div className="flex min-h-0 flex-1 flex-wrap content-start gap-2 overflow-hidden">
          <AnimatePresence>
            {view.players.names.map((n) => (
              <motion.span key={n} layout initial={{ opacity: 0, scale: 0.6 }} animate={{ opacity: 1, scale: 1 }} className="rounded-lg bg-panel px-3 py-1.5 text-[clamp(0.9rem,1.4vw,1.5rem)] font-medium">
                {n}
              </motion.span>
            ))}
          </AnimatePresence>
          {view.players.count === 0 && <p className="text-[clamp(1rem,1.4vw,1.4rem)] text-ink-3">En attente des premiers joueurs…</p>}
        </div>
        <div>
          <h3 className="mb-2 text-[clamp(0.9rem,1.2vw,1.2rem)] uppercase tracking-widest text-ink-3">Adversaires IA · {view.aiModeLabel}</h3>
          <div className="grid grid-cols-3 gap-3">
            {view.ais.map((a) => (
              <div key={a.system} className={`rounded-xl border border-line bg-panel p-3 ${a.skipped ? "opacity-40" : ""}`}>
                <div className="flex items-center gap-2 text-[clamp(0.95rem,1.4vw,1.5rem)] font-semibold">
                  <AiTag /> {a.label}
                </div>
                <div className="mt-1 text-[clamp(0.75rem,0.95vw,1rem)] text-ink-3">{a.skipped ? "Retiré de la partie" : aiBlurb(a.system)}</div>
              </div>
            ))}
            {view.ais.length === 0 && <p className="col-span-3 text-ink-3">Partie humains seulement.</p>}
          </div>
        </div>
      </section>
    </div>
  );
}

export function aiBlurb(system: string): string {
  return system === "standard" ? "Répond directement" : system === "reasoning" ? "Raisonne avant de répondre" : "Raisonne + vérifie ses hypothèses";
}
