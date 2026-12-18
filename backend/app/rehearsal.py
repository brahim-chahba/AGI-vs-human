"""Offline presenter rehearsal: one self-contained HTML file (no network, no external assets).

    python -m app.rehearsal [--pack rehearsal-v1] [--out ../build/rehearsal]

Presenter-only: it contains the answers (hidden until « Révéler »). It is written outside
the public frontend bundle. Use it to rehearse, or as the fallback when the network fails
completely: the class votes by show of hands and the presenter enters the counts.
AI predictions appear only if a genuine recording exists for this exact pack (same hash);
they are labelled « Exécution enregistrée ». Nothing is simulated in this file.
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
from typing import Any

from .config import get_settings
from .engine.packs import load_pack
from .sessions.cues import INTRO


def _recorded(pack: dict[str, Any], replay_dir: Path) -> dict[str, Any] | None:
    f = replay_dir / f"{pack['id']}-{pack['hash'][:12]}.summary.json"
    if not f.exists():
        return None
    data = json.loads(f.read_text(encoding="utf-8"))
    if data.get("hash") != pack["hash"]:
        return None  # a recording for different puzzles is never reused
    return data


def build(pack_id: str, out_dir: Path, replay_dir: Path) -> Path:
    pack = load_pack(pack_id)
    rec = _recorded(pack, replay_dir)
    questions = []
    for q in pack["questions"]:
        questions.append(
            {
                "key": q["key"],
                "round": q["round_label"],
                "phase": q["phase_label"],
                "instruction": q["instruction"],
                "examples": [
                    {
                        "input": e["input"],
                        "output": e["output"],
                        "skill": e.get("skill"),
                        "new": e.get("new", False),
                    }
                    for e in q["examples"]
                ],
                "test": q["test"],
                "options": [
                    {"letter": o["letter"], "grid": o["grid"], "label": o["label"]} for o in q["options"]
                ],
                "correct": q["correct"],
                "scored": q["scored"],
                "window": q["window_s"],
                "rule": q["reveal"].get("rule", ""),
                "steps": q["reveal"].get("steps") or [],
                "cue": INTRO.get(q["key"], ""),
                "discussion": pack["discussion"].get(q["key"])
                if isinstance(pack.get("discussion"), dict)
                else None,
            }
        )
    ai: dict[str, list[dict[str, Any]]] = {}
    if rec:
        for r in rec["results"]:
            ai.setdefault(r["key"], []).append(
                {
                    "system": r["system"],
                    "status": r["status"],
                    "choice": r.get("choice"),
                    "latency_ms": r.get("latency_ms"),
                }
            )
    data = {
        "pack": {"id": pack["id"], "title": pack["title"], "hash": pack["hash"]},
        "questions": questions,
        "recorded": {"at": rec.get("recorded_at"), "models": rec.get("models", {})} if rec else None,
        "ai": ai,
        "final": pack["discussion"].get("final") if isinstance(pack.get("discussion"), dict) else "",
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"rehearsal-{pack['id']}-{pack['hash'][:8]}.html"
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    out.write_text(
        TEMPLATE.replace("__DATA__", payload).replace("__TITLE__", html.escape(pack["title"])),
        encoding="utf-8",
    )
    return out


TEMPLATE = r"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Répétition hors ligne — __TITLE__</title>
<style>
:root{--deep:#06111f;--ground:#0b1c31;--panel:#10243d;--line:#1f3a5c;--ink:#e8f1ff;--ink2:#a9bfdc;--ink3:#6e88ab;--signal:#ffb547;--ok:#3ddc97;--bad:#ff6b5e;--draft:#62c6ff;
--c0:#0d1f36;--c1:#2f80ed;--c2:#ff8a1f;--c3:#27c26c;--c4:#9b5de5;--oa:#e5484d;--ob:#3e63dd;--oc:#e2b203;--od:#2b9a66}
*{box-sizing:border-box}html,body{margin:0;height:100%;background:var(--ground);color:var(--ink);font:16px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
body{background-image:linear-gradient(rgba(98,198,255,.05) 1px,transparent 1px),linear-gradient(90deg,rgba(98,198,255,.05) 1px,transparent 1px);background-size:32px 32px}
.warn{background:var(--signal);color:var(--deep);padding:6px 16px;font-weight:600;font-size:14px;display:flex;justify-content:space-between;gap:16px}
main{padding:2vh 2.2vw;display:flex;flex-direction:column;gap:2vh;height:calc(100% - 34px)}
h1{font:900 clamp(1.6rem,3vw,3.2rem)/1 "Arial Narrow",Impact,sans-serif;text-transform:uppercase;margin:0}
.phase{background:var(--signal);color:var(--deep);border-radius:999px;padding:2px 12px;font-weight:600;margin-left:12px;font-size:.5em;vertical-align:middle}
.instr{color:var(--ink2);font-size:clamp(1rem,1.6vw,1.8rem);margin:.3em 0 0}
.row{display:flex;gap:1.6vw;align-items:center;justify-content:center;flex-wrap:wrap}
.pair{display:flex;gap:.6vw;align-items:center;border:1px solid var(--line);background:rgba(16,36,61,.6);border-radius:12px;padding:.7vw;position:relative}
.pair.new{border-color:var(--signal);background:rgba(255,181,71,.1)}.pair.test{border:2px solid var(--draft)}
.tag{position:absolute;top:-1.3em;left:8px;font-size:12px;text-transform:uppercase;letter-spacing:.08em;color:var(--ink3)}
.grid{display:grid;gap:2px;background:var(--line);padding:2px;border-radius:6px}
.grid div{border-radius:2px;display:flex;align-items:center;justify-content:center;font:500 11px ui-monospace,monospace;color:rgba(255,255,255,.8)}
.opts{display:grid;grid-template-columns:repeat(4,1fr);gap:1.2vw}
.opt{border:2px solid var(--line);background:rgba(16,36,61,.7);border-radius:16px;padding:.9vw;display:flex;flex-direction:column;gap:8px;align-items:center}
.opt.ok{border-color:var(--ok);background:rgba(61,220,151,.1)}
.mark{display:inline-flex;width:2.2rem;height:2.2rem;border-radius:8px;align-items:center;justify-content:center;color:#fff;font-weight:900;font-size:1.3rem}
.head{display:flex;width:100%;align-items:center;gap:8px}.letter{font:900 1.8rem "Arial Narrow",sans-serif}
.vote{margin-left:auto;display:flex;align-items:center;gap:6px}.vote button{width:2rem;height:2rem;border-radius:8px;border:1px solid var(--line);background:var(--deep);color:var(--ink);font-size:1.1rem}
.vote span{font:600 1.6rem ui-monospace,monospace;min-width:2ch;text-align:center}
.insuff{display:flex;align-items:center;justify-content:center;text-align:center;border:2px dashed var(--ink3);border-radius:10px;color:var(--ink2);font-weight:600;padding:8px}
.bar{display:flex;gap:12px;align-items:center;flex-wrap:wrap}.bar button{border-radius:10px;border:1px solid var(--line);background:var(--deep);color:var(--ink);padding:8px 14px;font-size:15px}
.bar button.primary{background:var(--signal);color:var(--deep);font-weight:700;border:none}
.timer{font:600 2rem ui-monospace,monospace;color:var(--signal);min-width:3ch}
.reveal{border-top:1px solid var(--line);padding-top:1.4vh;display:none;gap:2vw;align-items:flex-start;flex-wrap:wrap}.reveal.on{display:flex}
.rule{color:var(--ok);font:700 clamp(1.2rem,2.2vw,2.4rem) "Arial Narrow",sans-serif;text-transform:uppercase}
.ai{color:var(--ink2);font-size:14px}.ai b{color:var(--ink)}.label{font-size:12px;border:1px solid var(--ink3);border-radius:999px;padding:1px 8px;color:var(--ink2)}
.cue{color:var(--ink3);font-size:14px;font-style:italic}.legend span{display:inline-flex;gap:4px;align-items:center;margin-right:12px;color:var(--ink2);font-size:13px}
.legend i{width:14px;height:14px;border-radius:3px;display:inline-block}
</style></head><body>
<div class="warn"><span>RÉPÉTITION HORS LIGNE · PRÉSENTATEUR UNIQUEMENT · contient les réponses (masquées jusqu’à « Révéler ») · ne pas publier</span><span id="nav"></span></div>
<main id="app"></main>
<script>
const D = __DATA__;
const FILL = ["var(--c0)","var(--c1)","var(--c2)","var(--c3)","var(--c4)"], NAMES=["vide","bleu","orange","vert","violet"];
const MARK = {A:["▲","var(--oa)"],B:["◆","var(--ob)"],C:["●","var(--oc)"],D:["■","var(--od)"]};
let i = 0; const votes = {}; const revealed = {}; let timer=null, left=0;
const el = (t, a={}, ...c) => { const e=document.createElement(t); for (const [k,v] of Object.entries(a)) { if (k==="class") e.className=v; else if (k.startsWith("on")) e.addEventListener(k.slice(2),v); else e.setAttribute(k,v);} for (const x of c.flat()) if (x!=null) e.append(x.nodeType?x:document.createTextNode(String(x))); return e; };
function grid(g, px) { const n=g[0].length, m=g.length; const d=el("div",{class:"grid",role:"img","aria-label":`Grille ${m}×${n}`}); d.style.gridTemplateColumns=`repeat(${n},1fr)`; d.style.width=px+"px";
  for (const r of g) for (const v of r) { const c=el("div",{},v && px/n>=20? v:""); c.style.background=FILL[v]; c.style.aspectRatio="1"; d.append(c);} return d; }
function stageOk(q){ return q.key==="q3a"||q.key==="q3b" ? !!revealed.q3c : !!revealed[q.key]; }
function render() {
  const q = D.questions[i]; const app=document.getElementById("app"); app.innerHTML="";
  document.getElementById("nav").textContent = `Question ${i+1}/${D.questions.length} · ← → pour naviguer · Espace = chrono · R = révéler`;
  const v = votes[q.key] ??= Object.fromEntries(q.options.map(o=>[o.letter,0]));
  const W = Math.min(innerWidth*0.86/(q.examples.length*2+1.7+q.examples.length*.35), innerHeight*0.22, 220);
  const O = Math.min(innerWidth*0.86/5, innerHeight*0.24, 220);
  app.append(el("div",{}, el("h1",{}, q.round, q.phase? el("span",{class:"phase"},q.phase):null, q.scored?null:el("span",{class:"phase",style:"background:transparent;border:1px solid var(--ink3);color:var(--ink2)"},"non notée")),
    el("p",{class:"instr"}, q.instruction), el("p",{class:"cue"}, "Repère : ", q.cue)));
  app.append(el("div",{class:"row",style:"padding-top:1.4vh"},
    q.examples.map((e,k)=>el("div",{class:"pair"+(e.new?" new":"")}, el("span",{class:"tag"}, e.new?"Nouvel exemple":`Exemple ${k+1}`, e.skill?` · compétence ${e.skill}`:""), grid(e.input,W),"→",grid(e.output,W))),
    el("div",{class:"pair test"}, el("span",{class:"tag",style:"color:var(--draft)"},"Test"), grid(q.test,W), el("b",{style:`font-size:${W*.5}px;color:var(--draft);width:${W*.6}px;text-align:center`},"?"))));
  const ok = stageOk(q);
  app.append(el("div",{class:"opts"}, q.options.map(o=>el("div",{class:"opt"+(ok&&o.letter===q.correct?" ok":"")},
    el("div",{class:"head"}, el("span",{class:"mark",style:`background:${MARK[o.letter][1]}`},MARK[o.letter][0]), el("span",{class:"letter"},o.letter),
      el("span",{class:"vote"}, el("button",{onclick:()=>{v[o.letter]=Math.max(0,v[o.letter]-1);render();},"aria-label":`moins ${o.letter}`},"−"), el("span",{},v[o.letter]), el("button",{onclick:()=>{v[o.letter]++;render();},"aria-label":`plus ${o.letter}`},"+"))),
    o.grid? grid(o.grid,O) : el("div",{class:"insuff",style:`width:${O}px;height:${O}px`},"Informations insuffisantes")))));
  app.append(el("div",{class:"bar"},
    el("span",{class:"timer",id:"timer"}, timer? left : q.window),
    el("button",{class:"primary",onclick:toggleTimer}, timer? "Pause" : "Chrono "+q.window+" s"),
    el("button",{onclick:reveal}, q.key==="q3a"||q.key==="q3b" ? "Révélé après l’étape 3" : "Révéler"),
    el("span",{class:"legend"}, [1,2,3,4].map(c=>el("span",{},el("i",{style:`background:${FILL[c]}`}),`${c} ${NAMES[c]}`))),
    aiLine(q)));
  const rv = el("div",{class:"reveal"+(ok?" on":"")});
  if (ok) {
    rv.append(el("div",{}, el("div",{class:"rule"}, q.correct?`Bonne réponse ${q.correct} — `:"Non notée — ", q.rule),
      el("div",{class:"row",style:"justify-content:flex-start;margin-top:8px"}, q.steps.map((s,k)=>el("div",{style:"display:flex;flex-direction:column;align-items:center;gap:4px"}, grid(s.grid,Math.min(W,140)), el("small",{style:"color:var(--ink2)"},k===0?"Grille de test":s.label))))));
    if (q.key==="q3c") rv.append(summary3());
    if (i===D.questions.length-1 && D.final) rv.append(el("p",{class:"rule",style:"color:var(--draft)"}, D.final));
  }
  app.append(rv);
}
function aiLine(q){
  if (!D.recorded) return el("span",{class:"ai"},"Aucune prédiction IA enregistrée pour ce pack : les IA ne jouent pas hors ligne.");
  const rows = D.ai[q.key]||[]; const show = stageOk(q);
  return el("span",{class:"ai"}, el("span",{class:"label"},`Exécution enregistrée · ${D.recorded.at?.slice(0,10)??""}`), " ",
    rows.map(r=>el("span",{style:"margin-right:10px"}, `${r.system} : `, el("b",{}, show? (r.choice ?? r.status) : "caché"))));
}
function summary3(){
  const t = k => { const v=votes[k]||{}; const n=Object.values(v).reduce((a,b)=>a+b,0); return [v,n]; };
  const [a,na]=t("q3a"), [b,nb]=t("q3b"), [c,nc]=t("q3c"); const qa=D.questions.find(q=>q.key==="q3a"), qb=D.questions.find(q=>q.key==="q3b"), qc=D.questions.find(q=>q.key==="q3c");
  const ins = qa.options.find(o=>!o.grid)?.letter;
  return el("div",{class:"ai"}, el("b",{},"Vote à main levée (agrégé) : "),
    `étape 1 « insuffisant » ${a[ins]??0}/${na} · étape 2 règle cible ${b[qb.correct]??0}/${nb} · transfert correct ${c[qc.correct]??0}/${nc}. Chiffres de répétition, non appariés par personne.`);
}
function toggleTimer(){ const q=D.questions[i]; if (timer){clearInterval(timer);timer=null;render();return;} left=q.window; timer=setInterval(()=>{left--; const t=document.getElementById("timer"); if(t) t.textContent=left; if(left<=0){clearInterval(timer);timer=null;render();}},1000); render(); }
function reveal(){ const q=D.questions[i]; if (q.key==="q3a"||q.key==="q3b") return; revealed[q.key]=true; render(); }
addEventListener("keydown",e=>{ if(e.key==="ArrowRight"&&i<D.questions.length-1){i++;clearInterval(timer);timer=null;render();} else if(e.key==="ArrowLeft"&&i>0){i--;clearInterval(timer);timer=null;render();} else if(e.key===" "){e.preventDefault();toggleTimer();} else if(e.key==="r"||e.key==="R"){reveal();} });
addEventListener("resize",render); render();
</script></body></html>
"""


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m app.rehearsal")
    ap.add_argument("--pack", default="rehearsal-v1")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    s = get_settings()
    out_dir = Path(a.out) if a.out else Path(s.data_dir).parent / "build" / "rehearsal"
    path = build(a.pack, out_dir, Path(s.replay_dir))
    print(path)


if __name__ == "__main__":
    main()
