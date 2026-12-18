"""De-identified exports (JSON, CSV). Pseudonyms only; no IPs, cookies or credentials."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

from sqlalchemy import select

from ..sessions.rules import State
from ..sessions.service import GameService, Runtime
from ..storage.models import AIJob, Answer, GameEvent, ModelCall, ToolEvent
from .live import live_metrics

FORMULA_PREFIX = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(v: Any) -> Any:
    """Mitigate spreadsheet formula injection for string cells."""
    if isinstance(v, str) and v.startswith(FORMULA_PREFIX):
        return "'" + v
    return v


def to_csv(rows: list[dict[str, Any]], columns: list[str]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({c: safe_cell(r.get(c)) for c in columns})
    return "\ufeff" + buf.getvalue()  # UTF-8 BOM for spreadsheet compatibility


async def session_records(svc: GameService, rt: Runtime) -> dict[str, Any]:
    async with svc.db.session() as s:
        answers = list((await s.execute(select(Answer).where(Answer.game_id == rt.id))).scalars().all())
        jobs = list((await s.execute(select(AIJob).where(AIJob.game_id == rt.id))).scalars().all())
        job_ids = [j.id for j in jobs]
        calls = (
            list(
                (
                    await s.execute(
                        select(ModelCall).where(
                            ModelCall.owner_kind == "ai_job", ModelCall.owner_id.in_(job_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            if job_ids
            else []
        )
        tools = (
            list(
                (
                    await s.execute(
                        select(ToolEvent).where(
                            ToolEvent.owner_kind == "ai_job", ToolEvent.owner_id.in_(job_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            if job_ids
            else []
        )
        events = list(
            (
                await s.execute(
                    select(GameEvent).where(GameEvent.game_id == rt.id).order_by(GameEvent.revision)
                )
            )
            .scalars()
            .all()
        )
    qkey = {q.id: k for k, q in rt.questions.items()}
    pseudo = {pid: p.pseudonym for pid, p in rt.players.items()}
    ans_rows = [
        {
            "game": rt.code,
            "question": qkey.get(a.question_id),
            "round": rt.qdefs[qkey[a.question_id]]["round_id"] if a.question_id in qkey else None,
            "phase": rt.qdefs[qkey[a.question_id]]["phase_id"] if a.question_id in qkey else None,
            "participant": pseudo.get(a.player_id, "?"),
            "kind": rt.players[a.player_id].kind if a.player_id in rt.players else "?",
            "system": rt.players[a.player_id].system if a.player_id in rt.players else None,
            "source": a.source,
            "choice": a.choice,
            "status": a.status,
            "confidence": a.confidence,
            "elapsed_ms": a.elapsed_ms,
            "received_at": a.received_at,
            "correct": a.correct,
            "late": a.late,
            "points": a.points,
        }
        for a in answers
    ]
    job_rows = [
        {
            "game": rt.code,
            "question": qkey.get(j.question_id),
            "system": j.system,
            "attempt": j.attempt,
            "status": j.status,
            "source_mode": j.source_mode,
            "provider": j.provider,
            "model": j.model,
            "settings": j.settings_json,
            "prompt_hash": j.prompt_hash,
            "started_at": j.started_at,
            "finished_at": j.finished_at,
            "latency_ms": j.latency_ms,
            "choice": j.choice,
            "confidence": j.confidence,
            "usage": j.usage_json,
            "model_calls": j.model_calls,
            "tool_calls": j.tool_calls,
            "error": j.error,
            "recorded_at": j.recorded_at,
            "trace": j.trace_json,
        }
        for j in jobs
    ]
    return {
        "answers": ans_rows,
        "ai_jobs": job_rows,
        "model_calls": [
            {
                "job": c.owner_id,
                "seq": c.seq,
                "provider": c.provider,
                "model": c.model,
                "source_mode": c.source_mode,
                "request_hash": c.request_hash,
                "request": json.loads(c.request_json),
                "response": json.loads(c.response_json) if c.response_json else None,
                "status": c.status,
                "latency_ms": c.latency_ms,
                "usage": json.loads(c.usage_json),
            }
            for c in calls
        ],
        "tool_events": [
            {
                "job": t.owner_id,
                "seq": t.seq,
                "tool": t.tool,
                "args": json.loads(t.args_json),
                "result": json.loads(t.result_json),
                "status": t.status,
                "elapsed_ms": t.elapsed_ms,
            }
            for t in tools
        ],
        "events": [
            {
                "revision": e.revision,
                "type": e.type,
                "payload": json.loads(e.payload_json),
                "at": e.created_at,
            }
            for e in events
        ],
    }


async def export_session(svc: GameService, rt: Runtime, fmt: str) -> tuple[str, str, str]:
    """Returns (content, media type, filename)."""
    recs = await session_records(svc, rt)
    if fmt == "json":
        ended = rt.state == State.ENDED
        pack = (
            rt.pack
            if ended
            else {
                k: v
                for k, v in rt.pack.items()
                if k in ("id", "kind", "title", "seed", "hash", "engine_version")
            }
        )
        doc = {
            "export_version": 1,
            "labels": {
                "human": "Classe en direct",
                "live": "IA en direct",
                "replay": "Exécution enregistrée (non indépendante)",
                "simulation": "Simulation (exclue des résultats)",
            },
            "game": {
                "code": rt.code,
                "state": rt.state,
                "ai_mode": rt.ai_mode,
                "pack_id": rt.pack["id"],
                "pack_hash": rt.pack["hash"],
                "engine_version": rt.pack.get("engine_version"),
                "settings": rt.settings,
                "created_at": rt.created_at,
            },
            "pack": pack,
            "expected_outputs_included": ended,
            "questions": [
                {
                    "key": k,
                    "status": q.status,
                    "window_s": q.window_s,
                    "opened_at": q.opened_at,
                    "deadline": q.deadline,
                    "closed_at": q.closed_at,
                    "shortened": q.shortened,
                }
                for k, q in rt.questions.items()
            ],
            "participants": [
                {
                    "pseudonym": p.pseudonym,
                    "kind": p.kind,
                    "system": p.system,
                    "joined_at": p.joined_at,
                    "active": p.active,
                }
                for p in rt.players.values()
            ],
            "metrics": await live_metrics(svc, rt),
            **recs,
        }
        return json.dumps(doc, ensure_ascii=False, indent=1), "application/json", f"session-{rt.code}.json"
    if fmt == "answers.csv":
        cols = [
            "game",
            "question",
            "round",
            "phase",
            "participant",
            "kind",
            "system",
            "source",
            "choice",
            "status",
            "confidence",
            "elapsed_ms",
            "received_at",
            "correct",
            "late",
            "points",
        ]
        return to_csv(recs["answers"], cols), "text/csv; charset=utf-8", f"answers-{rt.code}.csv"
    if fmt == "ai.csv":
        cols = [
            "game",
            "question",
            "system",
            "attempt",
            "status",
            "source_mode",
            "provider",
            "model",
            "settings",
            "prompt_hash",
            "latency_ms",
            "choice",
            "confidence",
            "usage",
            "model_calls",
            "tool_calls",
            "error",
            "recorded_at",
        ]
        return to_csv(recs["ai_jobs"], cols), "text/csv; charset=utf-8", f"ai-{rt.code}.csv"
    if fmt == "summary.csv":
        m = await live_metrics(svc, rt)
        rows = [{**q, "source": "human"} for q in m["questions"]]
        cols = [
            "key",
            "round",
            "phase",
            "status",
            "scored",
            "primary",
            "shortened",
            "eligible",
            "responses",
            "correct",
            "accuracyOfResponses",
            "accuracyOfEligible",
            "insufficient",
            "medianTimeMs",
            "classAnswer",
            "source",
        ]
        return to_csv(rows, cols), "text/csv; charset=utf-8", f"summary-{rt.code}.csv"
    raise ValueError("unknown export format")
