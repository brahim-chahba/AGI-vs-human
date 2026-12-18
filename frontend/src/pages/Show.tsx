import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../lib/api";
import { useGame } from "../lib/socket";
import type { ScreenView } from "../lib/types";
import { Stage, type Progress } from "../stage/Stage";
import { ConnBanner, Logo, Spinner } from "../components/Bits";

/** Read-only projector view (no controls). Useful for a second screen or a backup display. */
export default function Show() {
  const params = useParams();
  const [code, setCode] = useState<string | null>(params.code ?? null);
  const [none, setNone] = useState(false);
  useEffect(() => {
    if (params.code) return;
    let stop = false;
    const find = () => api<{ code: string }>("/api/active").then((a) => { if (!stop) { setCode(a.code); setNone(false); } }).catch(() => { if (!stop) setNone(true); });
    void find();
    const t = window.setInterval(() => { if (!code) void find(); }, 3000);
    return () => { stop = true; window.clearInterval(t); };
  }, [params.code, code]);
  if (!code) return <div className="blueprint flex h-full flex-col items-center justify-center gap-4"><Logo />{none ? <p className="text-ink-2">Aucune partie en cours.</p> : <Spinner />}</div>;
  return <ShowCode code={code} />;
}

function ShowCode({ code }: { code: string }) {
  const [progress, setProgress] = useState<Progress | null>(null);
  const { view, setView, conn } = useGame<ScreenView>("screen", code, (name, data) => {
    if (name === "submission_count") setProgress(data as unknown as Progress);
    if (name === "participant_count") setView((v) => (v ? { ...v, players: { count: data.count as number, names: data.names as string[] } } : v));
  });
  useEffect(() => { setProgress(null); }, [view?.question?.key, view?.state]);
  if (!view) return <div className="flex h-full items-center justify-center"><Spinner /></div>;
  return (
    <div className="h-full w-full">
      <ConnBanner conn={conn} />
      <Stage view={view} progress={progress} />
    </div>
  );
}
