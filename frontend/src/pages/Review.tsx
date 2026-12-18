import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../lib/api";
import { Logo, Panel, SourceBadge, Spinner } from "../components/Bits";
import { Grid } from "../components/Grid";

const Q_STATUS: Record<string, string> = { pending: "à venir", open: "ouverte", closed: "verrouillée", revealed: "révélée", skipped: "passée" };

/* eslint-disable @typescript-eslint/no-explicit-any */
type Any = any;

const pct = (v: number | null | undefined) => (v == null ? "—" : `${v.toLocaleString("fr-FR")} %`);
const frac = (o: { n?: number; k?: number; of?: number } | undefined) => (o ? `${o.n ?? o.k ?? 0} / ${o.of ?? o.n ?? 0}` : "—");

export default function Review() {
  const { gameId = "" } = useParams();
  const [tab, setTab] = useState<"live" | "bench">("live");
  return (
    <div className="blueprint min-h-full">
      <div className="mx-auto flex max-w-6xl flex-col gap-5 p-5">
        <div className="flex items-center justify-between">
          <Logo />
          <Link to="/host" className="text-sm text-ink-2 underline">Espace présentateur</Link>
        </div>
        <div role="tablist" className="flex gap-2">
          <Tab active={tab === "live"} onClick={() => setTab("live")}>Classe en direct</Tab>
          <Tab active={tab === "bench"} onClick={() => setTab("bench")}>Benchmark automatisé</Tab>
        </div>
        {tab === "live" ? <LiveClass gameId={gameId} /> : <Bench />}
      </div>
    </div>
  );
}

function Tab({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return <button role="tab" aria-selected={active} onClick={onClick} className={`rounded-t-lg px-4 py-2 font-display text-xl font-black uppercase ${active ? "bg-panel text-signal" : "text-ink-3"}`}>{children}</button>;
}

function LiveClass({ gameId }: { gameId: string }) {
  const nav = useNavigate();
  const [m, setM] = useState<Any>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api(`/api/sessions/${gameId}/research`).then(setM).catch((e) => setErr(e.message)); }, [gameId]);
  if (err) return <p className="text-bad">{err}</p>;
  if (!m) return <Spinner />;
  const r3 = m.round3;
  return (
    <div className="flex flex-col gap-5">
      <Panel className="flex flex-wrap items-center gap-4 p-4">
        <SourceBadge label={m.aiModeLabel} />
        <span>{m.participants} participants</span>
        {!m.scientificUse && <span className="rounded bg-signal/15 px-2 py-1 text-signal">Mode {m.aiModeLabel} : les résultats IA de cette séance ne sont pas des mesures et sont exclus des conclusions.</span>}
        <span className="text-sm text-ink-3">{m.note}</span>
      </Panel>
      <div className="grid gap-4 md:grid-cols-3">
        <Stat label="Exactitude individuelle médiane (questions principales)" value={pct(m.medianIndividualAccuracy)} sub={`${m.individualsMeasured} participants mesurés`} />
        <Stat label="Exactitude agrégée" value={`${m.pooled.correct} / ${m.pooled.responses}`} sub={`réponses correctes / réponses ; ${m.pooled.eligible} attendues`} />
        <Stat label="Auto-correction" value="N/A" sub={m.selfCorrection} />
      </div>
      <Panel className="overflow-x-auto p-4">
        <h2 className="mb-2 font-display text-2xl font-black uppercase">Par question</h2>
        <table className="w-full text-sm">
          <thead className="text-left text-ink-3"><tr><th>Question</th><th>Statut</th><th>Éligibles</th><th>Réponses</th><th>Correctes</th><th>% des réponses</th><th>% des éligibles</th><th>Insuffisant</th><th>Médiane</th></tr></thead>
          <tbody className="font-mono">
            {m.questions.map((q: Any) => (
              <tr key={q.key} className="border-t border-line">
                <td className="py-1">{q.key} <span className="font-sans text-ink-3">{q.round}</span>{q.primary && <span className="ml-1 text-signal">●</span>}</td>
                <td>{Q_STATUS[q.status] ?? q.status}{q.shortened ? " (raccourcie)" : ""}</td><td>{q.eligible}</td><td>{q.responses}</td><td>{q.correct ?? "—"}</td>
                <td>{pct(q.accuracyOfResponses)}</td><td>{pct(q.accuracyOfEligible)}</td><td>{q.insufficient}</td><td>{q.medianTimeMs != null ? `${(q.medianTimeMs / 1000).toFixed(1)} s` : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-xs text-ink-3">● réponse principale. Les points de jeu ne sont pas utilisés ici.</p>
      </Panel>
      <Panel className="p-4">
        <h2 className="mb-3 font-display text-2xl font-black uppercase">Manche 03 · ambiguïté</h2>
        <div className="grid gap-3 md:grid-cols-3">
          <Stat label="Reconnaissance de l’incertitude (étape 1)" value={frac(r3.uncertaintyRecognition)} sub={`cohorte ${r3.cohort}`} />
          <Stat label="Ont changé de réponse après l’indice" value={frac(r3.changedAfterClue)} sub="réponses appariées" />
          <Stat label={r3.targetAgreementBeforeAfter.label} value={`${r3.targetAgreementBeforeAfter.before} → ${r3.targetAgreementBeforeAfter.after}`} sub={`sur ${r3.targetAgreementBeforeAfter.of} ; ${r3.targetAgreementBeforeAfter.note}`} />
          <Stat label="Transfert réussi" value={frac(r3.transferSuccess)} sub={`${r3.dropouts} abandon(s) en cours de manche`} />
          <Stat label="Confiance moyenne" value={`${r3.meanConfidence.q3a ?? "—"} → ${r3.meanConfidence.q3b ?? "—"}`} sub="étape 1 → étape 2" />
        </div>
      </Panel>
      <Panel className="overflow-x-auto p-4">
        <h2 className="mb-2 font-display text-2xl font-black uppercase">Systèmes IA sur les mêmes tâches</h2>
        <table className="w-full text-sm">
          <thead className="text-left text-ink-3"><tr><th>Système</th><th>Source</th><th>Principales correctes à temps</th><th>Statuts</th><th>Latence médiane</th><th>Appels modèle</th><th>Appels outil</th><th>Modèles</th></tr></thead>
          <tbody className="font-mono">
            {m.ai.map((a: Any) => (
              <tr key={a.system} className="border-t border-line">
                <td className="py-1">{a.system}</td><td>{a.sourceLabel}</td><td>{a.primaryCorrectOnTime} / {a.primaryScheduled}</td>
                <td>{Object.entries(a.statuses).map(([k, v]) => `${k}:${v}`).join(" ")}</td>
                <td>{a.medianLatencyMs != null ? `${(a.medianLatencyMs / 1000).toFixed(1)} s` : "—"}</td><td>{a.modelCalls}</td><td>{a.toolCalls}</td><td className="text-xs">{a.models.join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-3 text-sm text-ink-2">
          Effet de l’outil (agent vs reasoning, même modèle) : {m.toolEffect.wins} gain(s), {m.toolEffect.losses} perte(s), {m.toolEffect.bothCorrect} égalité(s) correctes, {m.toolEffect.bothWrong} égalité(s) incorrectes, {m.toolEffect.missingOrInvalid} manquant(s)
          {m.toolEffect.differencePoints != null ? ` · différence ${m.toolEffect.differencePoints} points` : ""}. Échantillon très petit : descriptif uniquement.
        </p>
      </Panel>
      <Panel className="flex flex-wrap items-center gap-3 p-4">
        <span className="font-semibold">Exports (pseudonymes, sans IP) :</span>
        {["json", "answers.csv", "ai.csv", "summary.csv"].map((f) => (
          <a key={f} href={`/api/sessions/${gameId}/exports/${f}`} className="rounded-lg border border-line px-3 py-1 font-mono text-sm">{f}</a>
        ))}
        <button
          className="ml-auto rounded-lg border border-bad px-3 py-1 text-sm text-bad"
          onClick={async () => { if (confirm("Supprimer définitivement cette séance et ses réponses ?")) { await api(`/api/sessions/${gameId}`, { method: "DELETE" }); nav("/host"); } }}
        >
          Supprimer la séance
        </button>
      </Panel>
    </div>
  );
}

function Bench() {
  const [runs, setRuns] = useState<Any[] | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [res, setRes] = useState<Any>(null);
  useEffect(() => { api<{ runs: Any[] }>("/api/benchmarks").then((r) => { setRuns(r.runs); if (r.runs[0]) setSel(r.runs[0].id); }); }, []);
  useEffect(() => { if (sel) { setRes(null); api(`/api/benchmarks/${sel}`).then(setRes); } }, [sel]);
  if (!runs) return <Spinner />;
  if (runs.length === 0)
    return (
      <Panel className="p-5">
        <p>Aucun benchmark n’a encore été exécuté sur ce serveur : aucun résultat n’est affiché.</p>
        <p className="mt-2 font-mono text-sm text-ink-2">make benchmark-plan SEED=42 COUNT=100 · make benchmark-dry-run · make benchmark-live RUN_ID=…</p>
      </Panel>
    );
  return (
    <div className="flex flex-col gap-4">
      <Panel className="flex flex-wrap items-center gap-3 p-4">
        <label className="flex items-center gap-2">Run
          <select value={sel ?? ""} onChange={(e) => setSel(e.target.value)} className="rounded border border-line bg-deep px-2 py-1 font-mono">
            {runs.map((r) => <option key={r.id} value={r.id}>{r.id} · {r.mode} · {r.status}</option>)}
          </select>
        </label>
      </Panel>
      {!res ? <Spinner /> : <BenchDetail r={res} />}
      {res && sel && <Disagreements runId={sel} />}
    </div>
  );
}

const SYS_COLOR: Record<string, string> = { standard: "#A9BFDC", reasoning: "#62C6FF", agent: "#FFB547" };
const FAMILIES: [string, string][] = [["induction", "Induction"], ["composition", "Composition"], ["ambiguity", "Ambiguïté"], ["shift", "Changement de taille"]];

/** One bar per measured group, with its count. No line is drawn across unrelated families. */
function FamilyBars({ systems }: { systems: [string, Any][] }) {
  const W = 720, H = 220, pad = 30, groupW = (W - pad) / FAMILIES.length, barW = (groupW - 24) / Math.max(1, systems.length);
  return (
    <svg viewBox={`0 0 ${W} ${H + 40}`} className="w-full" role="img" aria-label="Exactitude par famille et par système">
      {[0, 50, 100].map((v) => (
        <g key={v}><line x1={pad} x2={W} y1={H - (v / 100) * (H - 20)} y2={H - (v / 100) * (H - 20)} stroke="#1f3a5c" /><text x={pad - 6} y={H - (v / 100) * (H - 20) + 4} fontSize="11" fill="#6E88AB" textAnchor="end">{v}</text></g>
      ))}
      {FAMILIES.map(([f, label], gi) => (
        <g key={f} transform={`translate(${pad + gi * groupW + 12},0)`}>
          {systems.map(([s, m], si) => {
            const v = m.by_family[f];
            if (!v) return null;
            const h = ((v.pct ?? 0) / 100) * (H - 20);
            return (
              <g key={s}>
                <rect x={si * barW} y={H - h} width={barW - 4} height={h} fill={SYS_COLOR[s] ?? "#888"} rx="2" />
                <text x={si * barW + (barW - 4) / 2} y={H - h - 4} fontSize="10" fill="#E8F1FF" textAnchor="middle">{v.k}/{v.n}</text>
              </g>
            );
          })}
          <text x={(groupW - 24) / 2} y={H + 18} fontSize="12" fill="#A9BFDC" textAnchor="middle">{label}</text>
        </g>
      ))}
      <g transform={`translate(${pad},${H + 30})`}>
        {systems.map(([s], i) => (<g key={s} transform={`translate(${i * 130},0)`}><rect width="10" height="10" fill={SYS_COLOR[s]} /><text x="14" y="9" fontSize="11" fill="#A9BFDC">{s}</text></g>))}
      </g>
    </svg>
  );
}

/** Time versus accuracy: one dot per system (median latency, primary exact match), labelled with n. */
function TimeAccuracy({ systems }: { systems: [string, Any][] }) {
  const pts = systems.map(([s, m]) => ({ s, x: m.efficiency.median_latency_ms as number | null, y: m.primary.pct as number | null, n: m.primary.n }));
  const xs = pts.map((p) => p.x ?? 0);
  const xmax = Math.max(1000, ...xs) * 1.15;
  const W = 420, H = 220, pad = 36;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label="Temps médian et exactitude par système">
      <line x1={pad} x2={W - 8} y1={H - pad} y2={H - pad} stroke="#1f3a5c" />
      <line x1={pad} x2={pad} y1={8} y2={H - pad} stroke="#1f3a5c" />
      <text x={W / 2} y={H - 6} fontSize="11" fill="#6E88AB" textAnchor="middle">latence médiane (s)</text>
      <text x={10} y={H / 2} fontSize="11" fill="#6E88AB" transform={`rotate(-90 10 ${H / 2})`} textAnchor="middle">exactitude %</text>
      {[0, 50, 100].map((v) => <text key={v} x={pad - 4} y={H - pad - (v / 100) * (H - pad - 12) + 4} fontSize="10" fill="#6E88AB" textAnchor="end">{v}</text>)}
      <text x={W - 8} y={H - pad + 14} fontSize="10" fill="#6E88AB" textAnchor="end">{(xmax / 1000).toFixed(0)}</text>
      {pts.filter((p) => p.x != null && p.y != null).map((p) => {
        const cx = pad + ((p.x as number) / xmax) * (W - pad - 12);
        const cy = H - pad - ((p.y as number) / 100) * (H - pad - 12);
        return <g key={p.s}><circle cx={cx} cy={cy} r="6" fill={SYS_COLOR[p.s]} /><text x={cx + 9} y={cy + 4} fontSize="11" fill="#E8F1FF">{p.s} (n={p.n})</text></g>;
      })}
    </svg>
  );
}

function Disagreements({ runId }: { runId: string }) {
  const [items, setItems] = useState<Any[] | null>(null);
  const [open, setOpen] = useState<Any>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    setItems(null); setOpen(null); setErr(null);
    api<{ items: Any[] }>(`/api/benchmarks/${runId}/disagreements`).then((r) => setItems(r.items)).catch((e) => setErr(e.message));
  }, [runId]);
  if (err) return <p className="text-bad">{err}</p>;
  if (!items) return <Spinner />;
  return (
    <Panel className="p-4">
      <h2 className="mb-2 font-display text-2xl font-black uppercase">Désaccords ({items.length})</h2>
      <p className="mb-2 text-sm text-ink-3">Requêtes où un système a la bonne grille et un autre non.</p>
      <div className="flex max-h-40 flex-wrap gap-1.5 overflow-y-auto">
        {items.map((it) => (
          <button key={`${it.task_id}-${it.query_key}`} onClick={() => api(`/api/benchmarks/${runId}/predictions/${it.task_id}/${it.query_key}`).then(setOpen)} className="rounded border border-line px-2 py-0.5 font-mono text-xs hover:border-signal">
            {it.task_id.split("-").slice(2).join("-")}/{it.query_key}
          </button>
        ))}
      </div>
      {open && <PredictionDetail d={open} />}
    </Panel>
  );
}

function PredictionDetail({ d }: { d: Any }) {
  return (
    <div className="mt-4 flex flex-col gap-3 border-t border-line pt-4 text-sm">
      <div className="font-mono">{d.task.id} · {d.query.key} · {d.task.family}/{d.task.subtype}{d.task.condition ? ` · ${d.task.condition}` : ""}{d.query.primary ? " · principale" : ""}</div>
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-ink-3">Preuves visibles :</span>
        {d.evidence.examples.map((e: Any, i: number) => (
          <span key={i} className="flex items-center gap-1">{e.skill && <span className="text-draft">{e.skill}</span>}<Grid grid={e.input} size={64} />→<Grid grid={e.output} size={64} /></span>
        ))}
        <span className="flex items-center gap-1 text-draft">test <Grid grid={d.evidence.test_input} size={64} /></span>
        <span className="flex items-center gap-1 text-ok">attendu {d.expected ? <Grid grid={d.expected} size={64} highlight="ok" /> : "non noté"}</span>
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        {Object.entries(d.systems).map(([s, v]: [string, Any]) => (
          <div key={s} className="rounded-lg bg-deep/50 p-3">
            <div className="mb-1 flex items-center justify-between"><b>{s}</b><span className={v.correct ? "text-ok" : v.correct === false ? "text-bad" : "text-ink-3"}>{v.correct ? "correct" : v.correct === false ? "incorrect" : v.status}</span></div>
            {v.grid ? <Grid grid={v.grid} size={96} mismatches={new Set((v.mismatchedCells ?? []).map((c: number[]) => `${c[0]},${c[1]}`))} /> : <div className="text-ink-3">{v.responseStatus ?? v.status}</div>}
            <div className="mt-1 font-mono text-xs text-ink-3">
              {v.mismatchedCells ? `${v.mismatchedCells.length} cellule(s) différente(s) · ` : ""}conf {v.confidence ?? "—"} · {v.latencyMs ?? "—"} ms · {v.provider} {v.model} · {v.sourceMode}
            </div>
            {v.config && <div className="break-all font-mono text-[10px] text-ink-3">{JSON.stringify(v.config)}</div>}
            {v.trace.filter((t: Any) => t.type === "tool" || t.program !== undefined).length > 0 && (
              <ul className="mt-2 flex flex-col gap-0.5 font-mono text-xs">
                {v.trace.filter((t: Any) => t.type === "tool" || t.program !== undefined).map((t: Any, i: number) => (
                  <li key={i} className={t.all_match || t.allMatch ? "text-ok" : "text-bad"}>
                    {JSON.stringify(t.program ?? t.args?.program)} → {t.status === "ok" || t.result?.status === "ok" ? `${t.compatible ?? t.result?.compatible_examples}/${t.checked ?? t.result?.examples_checked} ${(t.all_match ?? t.allMatch ?? t.result?.all_match) ? "accepté" : "rejeté"}` : `refusé ${t.error ?? t.result?.error ?? ""}`}
                  </li>
                ))}
              </ul>
            )}
            {v.error && <div className="mt-1 text-xs text-bad">{v.error}</div>}
          </div>
        ))}
      </div>
    </div>
  );
}

function BenchDetail({ r }: { r: Any }) {
  const systems = Object.entries(r.systems) as [string, Any][];
  return (
    <div className="flex flex-col gap-4">
      <Panel className="flex flex-wrap items-center gap-4 p-4">
        <span className={`rounded px-2 py-1 ${r.scientificUse ? "bg-ok/15 text-ok" : "bg-signal/15 text-signal"}`}>{r.label}</span>
        <span className="font-mono text-sm">{r.records} / {r.expected_records} prédictions {r.complete ? "(complet)" : "(incomplet : run en pause ou interrompu)"}</span>
        <span className="font-mono text-xs text-ink-3">manifeste {r.manifest.hash.slice(0, 12)} · graine {r.manifest.seed} · {r.manifest.count} tâches · statut {r.run.status}{r.run.stopReason ? ` (${r.run.stopReason})` : ""}</span>
      </Panel>
      <Panel className="overflow-x-auto p-4">
        <h2 className="mb-2 font-display text-2xl font-black uppercase">Exactitude principale (grille exacte)</h2>
        <table className="w-full text-sm">
          <thead className="text-left text-ink-3"><tr><th>Système</th><th>Correctes</th><th>%</th><th>IC 95 % (Wilson)</th><th>Induction</th><th>Composition</th><th>Ambiguïté</th><th>Changement de taille</th><th>Modèles</th></tr></thead>
          <tbody className="font-mono">
            {systems.map(([s, m]) => (
              <tr key={s} className="border-t border-line">
                <td className="py-1">{s}</td><td>{m.primary.k} / {m.primary.n}</td><td>{pct(m.primary.pct)}</td><td>{m.primary.ci95 ? `${m.primary.ci95[0]}–${m.primary.ci95[1]}` : "—"}</td>
                {["induction", "composition", "ambiguity", "shift"].map((f) => <td key={f}>{m.by_family[f] ? `${m.by_family[f].k}/${m.by_family[f].n}` : "—"}</td>)}
                <td className="text-xs">{m.models.join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-xs text-ink-3">Dénominateur fixe : une prédiction manquante, invalide, hors délai ou en erreur compte comme incorrecte.</p>
      </Panel>
      <div className="grid gap-4 md:grid-cols-[3fr_2fr]">
        <Panel className="p-4"><h3 className="mb-2 font-display text-xl font-black uppercase">Par famille (k/n)</h3><FamilyBars systems={systems} /></Panel>
        <Panel className="p-4"><h3 className="mb-2 font-display text-xl font-black uppercase">Temps et exactitude</h3><TimeAccuracy systems={systems} /></Panel>
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        {systems.map(([s, m]) => (
          <Panel key={s} className="p-4 text-sm">
            <h3 className="mb-2 font-display text-xl font-black uppercase">{s}</h3>
            <ul className="flex flex-col gap-1">
              <li>Composition par profondeur : {Object.entries(m.composition.by_depth).map(([k, v]: [string, Any]) => `${k} ${v.k}/${v.n}`).join(" · ")}</li>
              <li>Composition par condition : {Object.entries(m.composition.by_condition).map(([k, v]: [string, Any]) => `${k} ${v.k}/${v.n}`).join(" · ")}</li>
              <li>Changement de taille : appariée {m.shift.matched.k}/{m.shift.matched.n} → agrandie {m.shift.shifted.k}/{m.shift.shifted.n} (Δ {m.shift.delta_pp ?? "—"} points)</li>
              <li>Reconnaissance de l’incertitude : {m.ambiguity.uncertainty_recognition.k}/{m.ambiguity.uncertainty_recognition.n} · fausses abstentions {m.ambiguity.false_abstention.k}/{m.ambiguity.false_abstention.n}</li>
              <li>Révision {m.ambiguity.revision_correct.k}/{m.ambiguity.revision_correct.n} · transfert {m.ambiguity.transfer_correct.k}/{m.ambiguity.transfer_correct.n}</li>
              <li>Auto-correction : {m.self_correction}</li>
              <li className="font-mono text-xs text-ink-3">latence médiane {m.efficiency.median_latency_ms ?? "—"} ms · appels {m.efficiency.model_calls} · outil {m.efficiency.tool_calls} · {Object.entries(m.efficiency.usage).map(([k, v]) => `${k} ${v}`).join(" · ")} · {Object.entries(m.efficiency.statuses).map(([k, v]) => `${k}:${v}`).join(" ")}</li>
            </ul>
          </Panel>
        ))}
      </div>
      {r.tool_effect && (
        <Panel className="p-4 text-sm">
          <h3 className="mb-1 font-display text-xl font-black uppercase">Effet de l’outil de vérification</h3>
          <p>{r.tool_effect.comparison} : {r.tool_effect.wins} gain(s), {r.tool_effect.losses} perte(s), {r.tool_effect.ties_both_correct} + {r.tool_effect.ties_both_wrong} égalité(s) · différence {r.tool_effect.difference_pp ?? "—"} points · test exact des signes p = {r.tool_effect.exact_sign_test_p ?? "—"}</p>
        </Panel>
      )}
    </div>
  );
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <Panel className="p-4">
      <div className="tabular font-display text-3xl font-black text-signal">{value}</div>
      <div className="text-sm">{label}</div>
      {sub && <div className="mt-1 text-xs text-ink-3">{sub}</div>}
    </Panel>
  );
}
