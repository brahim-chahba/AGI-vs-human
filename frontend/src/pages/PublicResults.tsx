import { useEffect, useState } from "react";
import { api } from "../lib/api";
import type { BoardSummary, Option } from "../lib/types";
import { Grid } from "../components/Grid";
import { Mark } from "../components/Mark";
import { Logo, Panel, SourceBadge, Spinner } from "../components/Bits";

interface Published {
  key: string; roundLabel: string; correct: string | null; counts: Record<string, number>; responses: number; eligible: number;
  classAnswer: string | null; ais: { system: string; label: string; status: string; choice: string | null; correct: boolean | null; elapsedMs: number | null; sourceLabel: string }[];
  options: Option[]; rule: string | null;
}

/** Public, anonymous aggregates of the revealed questions (« Classe en direct »). */
export default function PublicResults() {
  const [data, setData] = useState<{ code: string; aiModeLabel: string; published: Published[]; summary: BoardSummary | null } | null>(null);
  const [none, setNone] = useState(false);
  useEffect(() => {
    api<{ code: string }>("/api/active")
      .then((a) => api<typeof data>(`/api/rooms/${a.code}/results`))
      .then(setData)
      .catch(() => setNone(true));
  }, []);
  return (
    <div className="blueprint min-h-full">
      <div className="mx-auto flex max-w-4xl flex-col gap-5 p-5">
        <Logo />
        <h1 className="font-display text-4xl font-black uppercase">Classe en direct</h1>
        <p className="text-ink-2">Résultats anonymes de la séance, question par question. Questions à choix multiple : ce n’est pas le benchmark automatisé (réponses en grille complète), présenté séparément.</p>
        {none && <p className="text-ink-3">Aucune partie en cours.</p>}
        {!data && !none && <Spinner />}
        {data && <SourceBadge label={data.aiModeLabel} />}
        {data?.published.map((p) => {
          const max = Math.max(1, ...Object.values(p.counts));
          return (
            <Panel key={p.key} className="p-4">
              <div className="mb-2 flex items-baseline justify-between"><h2 className="font-display text-2xl font-black uppercase">{p.roundLabel}</h2><span className="font-mono text-sm text-ink-3">{p.key} · {p.responses}/{p.eligible} réponses</span></div>
              {p.rule && <p className="mb-2 text-ok">Règle : {p.rule}</p>}
              <div className="flex flex-col gap-1.5">
                {p.options.map((o) => (
                  <div key={o.letter} className="flex items-center gap-2">
                    <Mark letter={o.letter} className="h-6 w-6 text-xs" />
                    {o.grid ? <Grid grid={o.grid} size={44} /> : <span className="w-[44px] text-[10px] leading-tight text-ink-3">insuff.</span>}
                    <div className="relative h-6 flex-1 rounded bg-line/60"><div className={`absolute inset-y-0 left-0 rounded ${o.letter === p.correct ? "bg-ok" : "bg-ink-3/70"}`} style={{ width: `${((p.counts[o.letter] ?? 0) / max) * 100}%` }} /><span className="absolute inset-y-0 left-2 flex items-center font-mono text-sm">{p.counts[o.letter] ?? 0}</span></div>
                    <span className="w-48 truncate text-xs text-ink-2">{p.ais.filter((a) => a.choice === o.letter).map((a) => a.label).join(", ")}</span>
                  </div>
                ))}
              </div>
            </Panel>
          );
        })}
      </div>
    </div>
  );
}
