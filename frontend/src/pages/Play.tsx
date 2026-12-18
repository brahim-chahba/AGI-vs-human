import { AnimatePresence, motion } from "motion/react";
import { useCallback, useEffect, useState } from "react";
import { api, ApiError, newRequestId } from "../lib/api";
import { useGame } from "../lib/socket";
import type { Option, PlayerView, Receipt } from "../lib/types";
import { Grid } from "../components/Grid";
import { Mark, MARKS } from "../components/Mark";
import { TimerBar, useNow } from "../components/Timer";
import { ConnBanner, Logo, Spinner } from "../components/Bits";

type Phase = { kind: "loading" } | { kind: "waiting" } | { kind: "join"; code: string } | { kind: "play"; code: string } | { kind: "error"; message: string };

export default function Play() {
  const [phase, setPhase] = useState<Phase>({ kind: "loading" });

  const discover = useCallback(async () => {
    try {
      const a = await api<{ code: string; joinable: boolean }>("/api/active");
      try {
        await api(`/api/rooms/${a.code}/state`);
        setPhase({ kind: "play", code: a.code });
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) setPhase(a.joinable ? { kind: "join", code: a.code } : { kind: "waiting" });
        else throw e;
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setPhase({ kind: "waiting" });
      else setPhase({ kind: "error", message: e instanceof Error ? e.message : "Erreur" });
    }
  }, []);

  useEffect(() => { void discover(); }, [discover]);
  useEffect(() => {
    if (phase.kind !== "waiting" && phase.kind !== "error") return;
    const t = window.setInterval(() => void discover(), 3000);
    return () => window.clearInterval(t);
  }, [phase.kind, discover]);

  return (
    <div className="blueprint flex min-h-full flex-col">
      <header className="flex items-center justify-between px-4 pt-[max(env(safe-area-inset-top),12px)] pb-2">
        <Logo small />
      </header>
      <main className="flex flex-1 flex-col px-4 pb-[max(env(safe-area-inset-bottom),16px)]">
        {phase.kind === "loading" && <Center><Spinner /></Center>}
        {phase.kind === "waiting" && (
          <Center>
            <h1 className="font-display text-4xl font-black uppercase">Patience…</h1>
            <p className="text-ink-2">La partie n’a pas encore commencé. Cette page se met à jour toute seule.</p>
          </Center>
        )}
        {phase.kind === "error" && <Center><p className="text-bad">{phase.message}</p><p className="text-ink-3">Nouvel essai automatique…</p></Center>}
        {phase.kind === "join" && <JoinForm code={phase.code} onJoined={() => setPhase({ kind: "play", code: phase.code })} />}
        {phase.kind === "play" && <Player code={phase.code} onLost={() => void discover()} />}
      </main>
    </div>
  );
}

function Center({ children }: { children: React.ReactNode }) {
  return <div className="flex flex-1 flex-col items-center justify-center gap-3 text-center">{children}</div>;
}

function JoinForm({ code, onJoined }: { code: string; onJoined: () => void }) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ message: string; suggestion?: string } | null>(null);
  const submit = async (n: string) => {
    setBusy(true);
    setErr(null);
    try {
      await api(`/api/rooms/${code}/join`, { body: { name: n } });
      onJoined();
    } catch (e) {
      if (e instanceof ApiError) setErr({ message: e.message, suggestion: e.body.suggestion as string | undefined });
      else setErr({ message: "Connexion impossible." });
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="mx-auto flex w-full max-w-sm flex-1 flex-col justify-center gap-4" onSubmit={(e) => { e.preventDefault(); if (name.trim()) void submit(name); }}>
      <h1 className="font-display text-5xl font-black uppercase leading-none">Humains <span className="text-signal">vs</span> IA</h1>
      <label className="flex flex-col gap-2">
        <span className="text-ink-2">Choisissez un pseudo</span>
        <input
          autoFocus
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={20}
          autoComplete="off"
          autoCapitalize="words"
          enterKeyHint="go"
          className="rounded-xl border-2 border-line bg-panel px-4 py-3 text-xl outline-none focus:border-signal"
          placeholder="ex. Sara"
          aria-describedby="privacy"
        />
      </label>
      {err && (
        <div role="alert" className="rounded-lg bg-bad/15 px-3 py-2 text-bad">
          {err.message}
          {err.suggestion && (
            <button type="button" className="ml-2 underline" onClick={() => { setName(err.suggestion!); void submit(err.suggestion!); }}>
              Prendre « {err.suggestion} »
            </button>
          )}
        </div>
      )}
      <button disabled={busy || !name.trim()} className="rounded-xl bg-signal py-4 font-display text-2xl font-black uppercase text-deep disabled:opacity-40">
        {busy ? <Spinner /> : "Rejoindre"}
      </button>
      <p id="privacy" className="text-sm text-ink-3">Pas de nom complet, pas d’e-mail. Seuls votre pseudo et vos réponses sont enregistrés, de façon temporaire.</p>
    </form>
  );
}

function storedRid(key: string): string {
  const k = `bt_rid_${key}`;
  let v = sessionStorage.getItem(k);
  if (!v) { v = newRequestId(); sessionStorage.setItem(k, v); }
  return v;
}

function Player({ code, onLost }: { code: string; onLost: () => void }) {
  const [kicked, setKicked] = useState(false);
  const { view, setView, conn, call } = useGame<PlayerView>("player", code, (name) => {
    if (name === "kicked") setKicked(true);
    if (name === "refused") onLost();
  });
  useWakeLock();

  const submit = useCallback(
    async (key: string, choice: string, confidence: number | null) => {
      const body = { questionKey: key, choice, confidence, requestId: storedRid(`${code}_${key}`) };
      let res: { ok: boolean; message: string; receipt?: Receipt; code?: string };
      try {
        res = await call("answer", body);
      } catch {
        // Socket unavailable: same request id over HTTP (idempotent on the server).
        try {
          res = await api(`/api/rooms/${code}/submissions`, { body });
        } catch (e) {
          res = { ok: false, message: e instanceof Error ? e.message : "Erreur" };
        }
      }
      if (res.ok && res.receipt) setView((v) => (v ? { ...v, myAnswer: res.receipt } : v));
      return res;
    },
    [call, code, setView],
  );

  if (kicked) return <Center><p className="text-xl">Vous avez été retiré de la partie par le présentateur.</p></Center>;
  if (!view) return <Center><Spinner /></Center>;
  return (
    <>
      <ConnBanner conn={conn} />
      <div className="mb-3 flex items-center justify-between text-sm text-ink-2">
        <span className="font-semibold text-ink">{view.me.name}</span>
        {view.standing && <span className="tabular font-mono">{view.standing.score} pts · {view.standing.rank}e</span>}
      </div>
      <AnimatePresence mode="wait">
        <motion.div key={`${view.state}-${view.question?.key}`} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} className="flex flex-1 flex-col">
          <PlayerScreen view={view} submit={submit} />
        </motion.div>
      </AnimatePresence>
    </>
  );
}

function PlayerScreen({ view, submit }: { view: PlayerView; submit: (k: string, c: string, conf: number | null) => Promise<{ ok: boolean; message: string }> }) {
  const q = view.question;
  const now = useNow(200);
  switch (view.state) {
    case "LOBBY":
      return (
        <Center>
          <div className="text-6xl" aria-hidden>✓</div>
          <h1 className="font-display text-4xl font-black uppercase">Vous êtes dans la partie !</h1>
          <p className="text-xl text-ink-2">Regardez l’écran.</p>
        </Center>
      );
    case "QUESTION_INTRO": {
      const cd = q?.countdownUntil ? Math.ceil(q.countdownUntil - now) : null;
      return (
        <Center>
          <div className="font-display text-3xl font-black uppercase">{q?.roundLabel}</div>
          {q?.phaseLabel && <div className="rounded-full bg-signal px-3 py-1 font-semibold text-deep">{q.phaseLabel}</div>}
          <div className="font-display text-7xl font-black text-signal">{cd && cd > 0 ? cd : "Prêts ?"}</div>
        </Center>
      );
    }
    case "QUESTION_OPEN":
      if (!q) return null;
      if (view.eligible === false) return <Center><p className="text-lg">Vous avez rejoint pendant cette question. Vous jouerez à la suivante !</p></Center>;
      if (view.myAnswer) return <Recorded receipt={view.myAnswer} q={q.key} />;
      return <AnswerPad view={view} submit={submit} />;
    case "QUESTION_CLOSED":
      return (
        <Center>
          {view.myAnswer ? <Recorded receipt={view.myAnswer} q={q?.key ?? ""} /> : <h1 className="font-display text-4xl font-black uppercase">Temps écoulé</h1>}
          {(q?.key === "q3a" || q?.key === "q3b") && <p className="text-ink-2">Résultats révélés après l’étape 3.</p>}
        </Center>
      );
    case "RESULTS": {
      const r = view.myResult;
      if (!r) return <Center><h1 className="font-display text-3xl font-black uppercase">Pas de réponse cette fois</h1><p className="text-ink-2">Regardez l’écran.</p></Center>;
      return (
        <Center>
          <motion.div initial={{ scale: 0.5 }} animate={{ scale: 1 }} className={`flex h-28 w-28 items-center justify-center rounded-full text-6xl ${r.correct ? "bg-ok text-deep" : "bg-bad text-deep"}`} aria-label={r.correct ? "Bonne réponse" : "Mauvaise réponse"}>
            {r.correct ? "✓" : "✗"}
          </motion.div>
          <div className="font-display text-5xl font-black">{r.scored ? `+${r.points} pts` : "Étape non notée"}</div>
          {view.standing && <div className="text-xl text-ink-2">Vous êtes {view.standing.rank}e sur {view.standing.of}</div>}
        </Center>
      );
    }
    case "LEADERBOARD":
      return (
        <Center>
          <div className="text-ink-2">Votre classement</div>
          <div className="font-display text-8xl font-black text-signal">{view.standing ? `${view.standing.rank}e` : "—"}</div>
          {view.standing && <div className="tabular font-mono text-xl">{view.standing.score} pts</div>}
        </Center>
      );
    case "PODIUM":
    case "ENDED":
      return (
        <Center>
          <div className="text-ink-2">Classement final</div>
          <div className="font-display text-8xl font-black text-signal">{view.standing ? `${view.standing.rank}e` : "—"}</div>
          {view.standing && view.standing.rank <= 3 && <div className="text-2xl font-semibold">Vous êtes sur le podium !</div>}
          {view.standing && <div className="tabular font-mono text-xl">{view.standing.score} pts</div>}
          {view.state === "ENDED" && <p className="mt-4 text-ink-3">Merci d’avoir joué. Vous pouvez fermer cette page.</p>}
        </Center>
      );
  }
}

function Recorded({ receipt, q }: { receipt: Receipt; q: string }) {
  return (
    <Center>
      <Mark letter={receipt.choice} className="h-24 w-24 text-5xl" />
      <h1 className="font-display text-4xl font-black uppercase" role="status">Réponse enregistrée</h1>
      {receipt.confidence != null && <p className="text-ink-2">Confiance : {receipt.confidence} %</p>}
      <p className="font-mono text-xs text-ink-3">reçu {receipt.receiptId} · {q}</p>
    </Center>
  );
}

function AnswerPad({ view, submit }: { view: PlayerView; submit: (k: string, c: string, conf: number | null) => Promise<{ ok: boolean; message: string }> }) {
  const q = view.question!;
  const [picked, setPicked] = useState<string | null>(null);
  const [conf, setConf] = useState(50);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const send = async (letter: string) => {
    setBusy(true);
    setErr(null);
    const r = await submit(q.key, letter, q.confidence ? conf : null);
    if (!r.ok) setErr(r.message);
    setBusy(false);
  };
  const tap = (o: Option) => {
    if (busy) return;
    if (navigator.vibrate) navigator.vibrate(15);
    if (q.confidence) setPicked(o.letter);
    else void send(o.letter);
  };
  return (
    <div className="flex flex-1 flex-col gap-3">
      <TimerBar openedAt={q.openedAt} deadline={q.deadline} />
      <p className="text-sm text-ink-2">{q.instruction}</p>
      <div className="grid flex-1 grid-cols-2 gap-3">
        {(q.options ?? []).map((o) => (
          <button
            key={o.letter}
            disabled={busy}
            onClick={() => tap(o)}
            aria-pressed={picked === o.letter}
            aria-label={`Option ${o.letter}${o.kind !== "grid" ? " : informations insuffisantes" : ""}`}
            className={`relative flex min-h-[9rem] flex-col items-center justify-center gap-2 rounded-2xl p-3 shadow-lg transition active:scale-95 ${picked === o.letter ? "ring-4 ring-white" : ""} ${picked && picked !== o.letter ? "opacity-50" : ""}`}
            style={{ background: MARKS[o.letter]?.color }}
          >
            <span className="absolute left-3 top-2 font-display text-3xl font-black text-white/95" aria-hidden>
              {MARKS[o.letter]?.shape}
            </span>
            {o.kind === "grid" && o.grid ? (
              <Grid grid={o.grid} size="min(30vw, 8.5rem)" digits="off" />
            ) : (
              <span className="px-2 text-center text-lg font-bold leading-tight text-white">Informations insuffisantes</span>
            )}
          </button>
        ))}
      </div>
      {q.confidence && (
        <div className="rounded-xl bg-panel p-3">
          <label className="flex items-center justify-between text-sm text-ink-2" htmlFor="conf">
            <span>Votre confiance</span>
            <span className="tabular font-mono text-lg text-ink">{conf} %</span>
          </label>
          <input id="conf" type="range" min={0} max={100} step={5} value={conf} onChange={(e) => setConf(Number(e.target.value))} className="mt-2 w-full accent-[var(--color-signal)]" />
          <button disabled={!picked || busy} onClick={() => picked && void send(picked)} className="mt-3 w-full rounded-xl bg-signal py-3 font-display text-xl font-black uppercase text-deep disabled:opacity-40">
            {busy ? <Spinner /> : picked ? `Envoyer ${picked}` : "Choisissez une réponse"}
          </button>
        </div>
      )}
      {err && <p role="alert" className="rounded-lg bg-bad/15 px-3 py-2 text-bad">{err}</p>}
    </div>
  );
}

function useWakeLock() {
  useEffect(() => {
    let lock: { release: () => Promise<void> } | null = null;
    const nav = navigator as Navigator & { wakeLock?: { request: (t: "screen") => Promise<{ release: () => Promise<void> }> } };
    const get = () => { nav.wakeLock?.request("screen").then((l) => { lock = l; }).catch(() => undefined); };
    get();
    const vis = () => { if (document.visibilityState === "visible") get(); };
    document.addEventListener("visibilitychange", vis);
    return () => { document.removeEventListener("visibilitychange", vis); void lock?.release().catch(() => undefined); };
  }, []);
}
