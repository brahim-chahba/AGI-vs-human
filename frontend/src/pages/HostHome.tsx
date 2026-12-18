import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError } from "../lib/api";
import { Grid } from "../components/Grid";
import { Mark } from "../components/Mark";
import { Logo, Panel, Spinner } from "../components/Bits";

interface Check { ok: boolean | null; detail?: string; model?: string; latency_ms?: number }
interface SessionRow { id: string; code: string; state: string; packId: string; aiMode: string; createdAt: string; expiresAt: string }

const QKEYS = ["q1", "q2", "q3a", "q3b", "q3c", "q4"];
const DEFAULT_WIN: Record<string, number> = { q1: 30, q2: 30, q3a: 25, q3b: 20, q3c: 20, q4: 30 };
const MODES = [
  { id: "live", label: "IA en direct", hint: "Appels réels aux fournisseurs configurés (facturables)." },
  { id: "replay", label: "Exécution enregistrée", hint: "Rejoue des réponses réelles enregistrées avant le cours." },
  { id: "simulation", label: "Simulation", hint: "Répétition seulement : étiquetée « Simulation », exclue des résultats." },
  { id: "human_only", label: "Humains seulement", hint: "Aucune IA." },
];

export default function HostHome() {
  const [auth, setAuth] = useState<boolean | null>(null);
  useEffect(() => { api<{ host: boolean }>("/api/auth/me").then((r) => setAuth(r.host)).catch(() => setAuth(false)); }, []);
  if (auth === null) return <div className="flex h-full items-center justify-center"><Spinner /></div>;
  return auth ? <Setup /> : <Login onOk={() => setAuth(true)} />;
}

function Login({ onOk }: { onOk: () => void }) {
  const [pw, setPw] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <div className="blueprint flex h-full items-center justify-center p-6">
      <form
        className="flex w-full max-w-sm flex-col gap-4"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setErr(null);
          try { await api("/api/auth/login", { body: { password: pw } }); onOk(); }
          catch (x) { setErr(x instanceof Error ? x.message : "Erreur"); }
          finally { setBusy(false); }
        }}
      >
        <Logo />
        <h1 className="font-display text-3xl font-black uppercase">Espace présentateur</h1>
        <input type="password" autoFocus autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} placeholder="Mot de passe" className="rounded-xl border-2 border-line bg-panel px-4 py-3 text-lg outline-none focus:border-signal" />
        {err && <p role="alert" className="text-bad">{err}</p>}
        <button disabled={busy || !pw} className="rounded-xl bg-signal py-3 font-display text-xl font-black uppercase text-deep disabled:opacity-40">{busy ? <Spinner /> : "Connexion"}</button>
      </form>
    </div>
  );
}

function Setup() {
  const nav = useNavigate();
  const [checks, setChecks] = useState<Record<string, Check> | null>(null);
  const [sessions, setSessions] = useState<SessionRow[]>([]);
  const [packKind, setPackKind] = useState<"rehearsal" | "generated">("rehearsal");
  const [seed, setSeed] = useState(1);
  const [mode, setMode] = useState("simulation");
  const [win, setWin] = useState(DEFAULT_WIN);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [reveal, setReveal] = useState(false);
  const packId = packKind === "rehearsal" ? "rehearsal-v1" : `generated-${seed}`;

  const load = useCallback(async () => {
    const [r, s] = await Promise.all([api<{ checks: Record<string, Check> }>("/api/host/readiness"), api<{ sessions: SessionRow[] }>("/api/sessions")]);
    setChecks(r.checks);
    setSessions(s.sessions);
    if (r.checks.mode?.detail) setMode((m) => (m === "simulation" ? String(r.checks.mode.detail) : m));
  }, []);
  useEffect(() => { void load(); }, [load]);

  const active = sessions.find((s) => s.state !== "ENDED");

  const create = async (replace: boolean) => {
    setBusy(true);
    setErr(null);
    try {
      const r = await api<{ gameId: string }>("/api/sessions", { body: { packId, aiMode: mode, windows: win, replace } });
      nav(`/host/${r.gameId}`);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "Erreur");
    } finally {
      setBusy(false);
    }
  };

  const doPreview = async () => {
    setErr(null);
    try { setPreview(await api<Preview>("/api/host/packs/preview", { body: { packId } })); setReveal(false); }
    catch (e) { setErr(e instanceof Error ? e.message : "Erreur"); }
  };

  return (
    <div className="blueprint min-h-full">
      <div className="mx-auto flex max-w-6xl flex-col gap-6 p-6">
        <div className="flex items-center justify-between">
          <Logo />
          <div className="flex gap-4 text-sm text-ink-2">
            <Link className="underline" to="/show">Écran projeté (lecture seule)</Link>
            <button className="underline" onClick={async () => { await api("/api/auth/logout", { body: {} }); location.reload(); }}>Déconnexion</button>
          </div>
        </div>

        <Panel className="p-5">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="font-display text-2xl font-black uppercase">Vérifications avant le cours</h2>
            <button onClick={() => void load()} className="rounded-lg border border-line px-3 py-1 text-sm">Revérifier</button>
          </div>
          {!checks ? <Spinner /> : (
            <ul className="grid gap-2 md:grid-cols-2">
              {Object.entries(checks).map(([k, c]) => (
                <li key={k} className="flex items-start gap-3 rounded-lg bg-deep/50 px-3 py-2">
                  <span className={`mt-0.5 font-mono ${c.ok ? "text-ok" : c.ok === false ? "text-bad" : "text-ink-3"}`}>{c.ok ? "✓" : c.ok === false ? "✗" : "–"}</span>
                  <span>
                    <span className="font-semibold">{CHECK_LABELS[k] ?? k}</span>
                    {c.model && <span className="ml-2 font-mono text-xs text-ink-3">{c.model}</span>}
                    {c.detail && <span className="block text-sm text-ink-2">{c.detail}</span>}
                  </span>
                </li>
              ))}
            </ul>
          )}
          <p className="mt-3 text-sm text-ink-3">Ces vérifications n’effectuent aucun appel facturable. Testez aussi l’URL publique sur un téléphone en données mobiles.</p>
        </Panel>

        {active && (
          <Panel className="flex flex-wrap items-center justify-between gap-3 border-signal/60 p-5">
            <div>
              <div className="text-sm uppercase tracking-widest text-ink-3">Partie en cours</div>
              <div className="font-mono text-xl">{active.code} · {active.state} · {active.aiMode}</div>
            </div>
            <Link to={`/host/${active.id}`} className="rounded-xl bg-signal px-5 py-3 font-display text-xl font-black uppercase text-deep">Reprendre</Link>
          </Panel>
        )}

        <Panel className="p-5">
          <h2 className="mb-4 font-display text-2xl font-black uppercase">Nouvelle partie</h2>
          <div className="grid gap-6 md:grid-cols-3">
            <fieldset className="flex flex-col gap-2">
              <legend className="mb-1 text-sm uppercase tracking-widest text-ink-3">Pack de questions</legend>
              <label className="flex items-center gap-2"><input type="radio" checked={packKind === "rehearsal"} onChange={() => setPackKind("rehearsal")} /> Répétition (annexe A, vérifié)</label>
              <label className="flex items-center gap-2"><input type="radio" checked={packKind === "generated"} onChange={() => setPackKind("generated")} /> Généré, graine
                <input type="number" min={1} value={seed} onChange={(e) => setSeed(Math.max(1, Number(e.target.value) || 1))} className="w-20 rounded border border-line bg-deep px-2 py-1" />
              </label>
              <button onClick={() => void doPreview()} className="mt-1 self-start rounded-lg border border-line px-3 py-1 text-sm">Aperçu du pack</button>
            </fieldset>
            <fieldset className="flex flex-col gap-2">
              <legend className="mb-1 text-sm uppercase tracking-widest text-ink-3">Adversaires IA</legend>
              {MODES.map((m) => (
                <label key={m.id} className="flex items-start gap-2">
                  <input type="radio" className="mt-1.5" checked={mode === m.id} onChange={() => setMode(m.id)} />
                  <span><span className="font-semibold">{m.label}</span><span className="block text-sm text-ink-3">{m.hint}</span></span>
                </label>
              ))}
            </fieldset>
            <fieldset className="flex flex-col gap-2">
              <legend className="mb-1 text-sm uppercase tracking-widest text-ink-3">Durées (secondes)</legend>
              <div className="grid grid-cols-3 gap-2">
                {QKEYS.map((k) => (
                  <label key={k} className="flex flex-col text-sm text-ink-2">
                    {k}
                    <input type="number" min={5} max={180} value={win[k]} onChange={(e) => setWin({ ...win, [k]: Number(e.target.value) })} className="rounded border border-line bg-deep px-2 py-1 text-ink" />
                  </label>
                ))}
              </div>
            </fieldset>
          </div>
          {err && <p role="alert" className="mt-4 rounded-lg bg-bad/15 px-3 py-2 text-bad">{err}</p>}
          <div className="mt-5 flex flex-wrap gap-3">
            <button disabled={busy} onClick={() => void create(false)} className="rounded-xl bg-signal px-6 py-3 font-display text-xl font-black uppercase text-deep disabled:opacity-40">Créer la partie</button>
            {active && (
              <button disabled={busy} onClick={() => { if (confirm("Terminer la partie en cours et en créer une nouvelle ?")) void create(true); }} className="rounded-xl border border-bad px-5 py-3 text-bad">
                Remplacer la partie en cours
              </button>
            )}
          </div>
        </Panel>

        {preview && <PackPreview p={preview} reveal={reveal} setReveal={setReveal} />}

        <Panel className="p-5">
          <h2 className="mb-3 font-display text-2xl font-black uppercase">Parties récentes</h2>
          <ul className="flex flex-col gap-1 text-sm">
            {sessions.map((s) => (
              <li key={s.id} className="flex flex-wrap items-center gap-3 font-mono">
                <span>{s.code}</span><span className="text-ink-3">{new Date(s.createdAt).toLocaleString("fr-FR")}</span><span>{s.state}</span><span className="text-ink-3">{s.packId} · {s.aiMode}</span>
                <Link className="text-draft underline" to={`/host/review/${s.id}`}>revue &amp; exports</Link>
              </li>
            ))}
            {sessions.length === 0 && <li className="text-ink-3">Aucune partie.</li>}
          </ul>
        </Panel>
      </div>
    </div>
  );
}

const CHECK_LABELS: Record<string, string> = {
  database: "Base de données", publicUrl: "URL publique (QR)", mode: "Mode IA du serveur",
  standard: "Standard LLM", reasoning: "Reasoning LLM", agent: "Augmented Agent",
};

interface Preview {
  id: string; title: string; hash: string;
  questions: { key: string; roundLabel: string; phaseLabel: string; instruction: string; examples: { input: number[][]; output: number[][] }[]; test: number[][]; options: { letter: string; kind: string; grid: number[][] | null; label: string }[]; correct: string | null; windowS: number; rule: string }[];
}

function PackPreview({ p, reveal, setReveal }: { p: Preview; reveal: boolean; setReveal: (v: boolean) => void }) {
  return (
    <Panel className="p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-display text-2xl font-black uppercase">{p.title} <span className="font-mono text-xs text-ink-3">{p.hash.slice(0, 12)}</span></h2>
        <label className="flex items-center gap-2 text-sm text-signal">
          <input type="checkbox" checked={reveal} onChange={(e) => setReveal(e.target.checked)} /> Afficher les réponses (ne pas projeter)
        </label>
      </div>
      <div className="flex flex-col gap-4">
        {p.questions.map((q) => (
          <div key={q.key} className="rounded-lg bg-deep/50 p-3">
            <div className="mb-2 text-sm"><b>{q.key}</b> · {q.roundLabel} {q.phaseLabel && `· ${q.phaseLabel}`} · {q.windowS} s</div>
            <div className="flex flex-wrap items-center gap-3">
              {q.examples.map((e, i) => (
                <span key={i} className="flex items-center gap-1"><Grid grid={e.input} size={56} />→<Grid grid={e.output} size={56} /></span>
              ))}
              <span className="flex items-center gap-1 text-draft">test <Grid grid={q.test} size={56} /></span>
              <span className="mx-2 h-10 w-px bg-line" />
              {q.options.map((o) => (
                <span key={o.letter} className={`flex items-center gap-1 rounded p-1 ${reveal && o.letter === q.correct ? "ring-2 ring-ok" : ""}`}>
                  <Mark letter={o.letter} className="h-5 w-5 text-xs" />
                  {o.grid ? <Grid grid={o.grid} size={48} /> : <span className="text-xs">insuff.</span>}
                </span>
              ))}
            </div>
            {reveal && <div className="mt-2 text-sm text-ok">Bonne réponse : {q.correct ?? "non notée"} — {q.rule}</div>}
          </div>
        ))}
      </div>
    </Panel>
  );
}
