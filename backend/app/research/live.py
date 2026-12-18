"""Descriptive research metrics for one live session, from raw records (no speed points).

The live game is multiple choice: an "exact match" here means choosing the option
whose grid equals the target. This is easier than constructing the grid (elimination
is possible); the automated benchmark keeps full-grid answers. See PROTOCOL.md.
"""

from __future__ import annotations

import statistics
from collections import Counter
from typing import Any

from sqlalchemy import select

from ..ai.base import SOURCE_LABELS, SYSTEMS
from ..engine.packs import INSUFFICIENT
from ..sessions.rules import QUESTION_ORDER
from ..sessions.service import GameService, Runtime
from ..storage.models import AIJob, Answer

PRIMARY = ("q1", "q2", "q3c", "q4")  # round 03's primary is the fresh transfer


def _pct(n: int, d: int) -> float | None:
    return round(100.0 * n / d, 1) if d else None


async def live_metrics(svc: GameService, rt: Runtime) -> dict[str, Any]:
    async with svc.db.session() as s:
        answers = list((await s.execute(select(Answer).where(Answer.game_id == rt.id))).scalars().all())
        jobs = list((await s.execute(select(AIJob).where(AIJob.game_id == rt.id))).scalars().all())
    qid = {q.id: k for k, q in rt.questions.items()}
    humans = {pid: p for pid, p in rt.players.items() if p.kind == "human" and p.active}
    by_q: dict[str, list[Answer]] = {k: [] for k in QUESTION_ORDER}
    for a in answers:
        if a.source == "human" and a.player_id in humans and a.question_id in qid:
            by_q[qid[a.question_id]].append(a)
    revealed = {k for k, q in rt.questions.items() if q.status == "revealed"}

    questions = []
    for k in QUESTION_ORDER:
        qd = rt.qdefs[k]
        q = rt.questions[k]
        rows = by_q[k]
        elig = svc.eligible_count(rt, k) if q.opened_at else 0
        correct = sum(1 for a in rows if a.correct)
        questions.append(
            {
                "key": k,
                "round": qd["round_label"],
                "phase": qd["phase_id"],
                "status": q.status,
                "scored": qd["scored"],
                "primary": k in PRIMARY,
                "shortened": q.shortened,
                "eligible": elig,
                "responses": len(rows),
                "correct": correct if qd["correct"] else None,
                "accuracyOfResponses": _pct(correct, len(rows)) if qd["correct"] else None,
                "accuracyOfEligible": _pct(correct, elig) if qd["correct"] else None,
                "insufficient": sum(1 for a in rows if a.status == INSUFFICIENT),
                "medianTimeMs": int(statistics.median([a.elapsed_ms for a in rows])) if rows else None,
                "classAnswer": Counter(a.choice for a in rows).most_common(1)[0][0] if rows else None,
            }
        )

    # Per-participant accuracy over the primary questions they were eligible for (missing = not correct).
    per_person = []
    for pid, p in humans.items():
        keys = [k for k in PRIMARY if k in revealed and svc.eligible(rt, p, k)]
        if not keys:
            continue
        got = sum(1 for k in keys for a in by_q[k] if a.player_id == pid and a.correct)
        per_person.append(got / len(keys))
    pooled_correct = sum(1 for k in PRIMARY if k in revealed for a in by_q[k] if a.correct)
    pooled_resp = sum(len(by_q[k]) for k in PRIMARY if k in revealed)
    pooled_elig = sum(
        svc.eligible_count(rt, k) for k in PRIMARY if k in revealed and rt.questions[k].opened_at
    )

    # Round 03.
    a_by = {a.player_id: a for a in by_q["q3a"]}
    b_by = {a.player_id: a for a in by_q["q3b"]}
    c_by = {a.player_id: a for a in by_q["q3c"]}
    target = rt.qdefs["q3b"]["correct"]
    paired = [pid for pid in a_by if pid in b_by]
    round3 = {
        "cohort": svc.eligible_count(rt, "q3a") if rt.questions["q3a"].opened_at else 0,
        "initialResponses": len(a_by),
        "uncertaintyRecognition": {
            "n": sum(1 for a in a_by.values() if a.status == INSUFFICIENT),
            "of": len(a_by),
        },
        "changedAfterClue": {
            "n": sum(1 for pid in paired if a_by[pid].choice != b_by[pid].choice),
            "of": len(paired),
        },
        "matchedTargetAfterClue": {
            "n": sum(1 for pid in paired if b_by[pid].choice == target),
            "of": len(paired),
        },
        "targetAgreementBeforeAfter": {
            "label": "Accord avec la règle cible avant et après l’indice",
            "before": sum(1 for pid in paired if a_by[pid].choice == target),
            "after": sum(1 for pid in paired if b_by[pid].choice == target),
            "of": len(paired),
            "note": "abstention counted as no target agreement; descriptive only",
        },
        "transferSuccess": {"n": sum(1 for a in c_by.values() if a.correct), "of": len(c_by)},
        "dropouts": len([pid for pid in a_by if pid not in b_by or pid not in c_by]),
        "meanConfidence": {
            k: round(statistics.mean([a.confidence for a in by_q[k] if a.confidence is not None]), 1)
            if any(a.confidence is not None for a in by_q[k])
            else None
            for k in ("q3a", "q3b")
        },
    }

    # AI systems on the same live tasks.
    ai: list[dict[str, Any]] = []
    for system in SYSTEMS:
        sj = {qid.get(j.question_id): j for j in jobs if j.system == system}
        prim = [sj.get(k) for k in PRIMARY if k in revealed]
        on_time_correct = sum(
            1
            for k in PRIMARY
            if k in revealed
            and sj.get(k)
            and sj[k].status in ("answer", "uncertain")
            and sj[k].choice == rt.qdefs[k]["correct"]
        )
        ai.append(
            {
                "system": system,
                "source": rt.ai_mode,
                "sourceLabel": SOURCE_LABELS.get(rt.ai_mode, rt.ai_mode),
                "primaryCorrectOnTime": on_time_correct,
                "primaryScheduled": len([k for k in PRIMARY if k in revealed]),
                "statuses": dict(Counter(j.status for j in sj.values() if j)),
                "medianLatencyMs": int(statistics.median([j.latency_ms for j in prim if j and j.latency_ms]))
                if any(j and j.latency_ms for j in prim)
                else None,
                "modelCalls": sum(int(j.model_calls) for j in sj.values() if j is not None),
                "toolCalls": sum(int(j.tool_calls) for j in sj.values() if j is not None),
                "models": sorted({j.model for j in sj.values() if j and j.model}),
                "q3aUncertain": bool(sj.get("q3a") and sj["q3a"].status == "uncertain"),
            }
        )

    # Verifier effect on the live tasks (same reasoning model with vs without the tool).
    pairs: list[dict[str, Any]] = []
    for k in PRIMARY:
        if k not in revealed:
            continue
        r = next((j for j in jobs if j.system == "reasoning" and qid.get(j.question_id) == k), None)
        g = next((j for j in jobs if j.system == "agent" and qid.get(j.question_id) == k), None)
        if r is None or g is None:
            pairs.append({"key": k, "outcome": "missing"})
            continue
        ok_r = r.status == "answer" and r.choice == rt.qdefs[k]["correct"]
        ok_g = g.status == "answer" and g.choice == rt.qdefs[k]["correct"]
        valid = r.status in ("answer", "uncertain", "late") and g.status in ("answer", "uncertain", "late")
        outcome = (
            "invalid_or_missing"
            if not valid
            else "win"
            if ok_g and not ok_r
            else "loss"
            if ok_r and not ok_g
            else "both_correct"
            if ok_g
            else "both_wrong"
        )
        pairs.append({"key": k, "outcome": outcome, "agentToolCalls": g.tool_calls})
    tally = Counter(p["outcome"] for p in pairs)
    complete = tally["win"] + tally["loss"] + tally["both_correct"] + tally["both_wrong"]

    return {
        "source": "Classe en direct",
        "aiMode": rt.ai_mode,
        "aiModeLabel": SOURCE_LABELS.get(rt.ai_mode, rt.ai_mode),
        "scientificUse": rt.ai_mode in ("live",),
        "note": "Comparaison descriptive : questions à choix multiple, interfaces humaines et encodages des modèles différents.",
        "participants": len(humans),
        "questions": questions,
        "medianIndividualAccuracy": round(100 * statistics.median(per_person), 1) if per_person else None,
        "individualsMeasured": len(per_person),
        "pooled": {"correct": pooled_correct, "responses": pooled_resp, "eligible": pooled_elig},
        "round3": round3,
        "ai": ai,
        "toolEffect": {
            "pairs": pairs,
            "wins": tally["win"],
            "losses": tally["loss"],
            "bothCorrect": tally["both_correct"],
            "bothWrong": tally["both_wrong"],
            "missingOrInvalid": tally["missing"] + tally["invalid_or_missing"],
            "differencePoints": round(100 * (tally["win"] - tally["loss"]) / complete, 1)
            if complete
            else None,
        },
        "selfCorrection": "N/A — non observable en direct (pas de seconde prédiction à preuves identiques)",
    }
