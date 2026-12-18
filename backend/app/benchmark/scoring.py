"""Benchmark metrics computed only from stored prediction records.

Denominators are explicit and fixed by the manifest: a missing, late, invalid or
errored prediction counts as not correct (it is never dropped from the denominator).
"""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from typing import Any

from ..ai.base import SYSTEMS

SOURCE_NOTE = {
    "live": "Benchmark automatisé — appels réels aux modèles",
    "replay": "Benchmark automatisé — exécution enregistrée (non indépendante)",
    "simulation": "Simulation — exclue des résultats scientifiques",
}


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (round(100 * max(0.0, centre - half), 1), round(100 * min(1.0, centre + half), 1))


def sign_test_p(wins: int, losses: int) -> float | None:
    """Exact two-sided binomial test on discordant pairs (McNemar exact)."""
    n = wins + losses
    if n == 0:
        return None
    k = min(wins, losses)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return round(min(1.0, 2 * tail), 4)


def _rate(k: int, n: int) -> dict[str, Any]:
    return {"k": k, "n": n, "pct": round(100 * k / n, 1) if n else None, "ci95": wilson(k, n)}


def score(
    manifest: dict[str, Any], rows: list[dict[str, Any]], mode: str, systems: tuple[str, ...] = SYSTEMS
) -> dict[str, Any]:
    tasks = {t["id"]: t for t in manifest["tasks"]}
    pred: dict[tuple[str, str, str], dict[str, Any]] = {
        (r["task_id"], r["query_key"], r["system"]): r for r in rows
    }

    def ok(tid: str, qk: str, s: str) -> bool:
        r = pred.get((tid, qk, s))
        return bool(r and r["correct"])

    def present(tid: str, qk: str, s: str) -> dict[str, Any] | None:
        return pred.get((tid, qk, s))

    out: dict[str, Any] = {
        "source": "Benchmark automatisé",
        "mode": mode,
        "label": SOURCE_NOTE.get(mode, mode),
        "scientificUse": mode == "live",
        "manifest": {
            "hash": manifest["hash"],
            "seed": manifest["seed"],
            "count": manifest["count"],
            "family_counts": manifest["family_counts"],
        },
        "expected_records": sum(len(t["queries"]) for t in tasks.values()) * len(systems),
        "records": len(rows),
        "systems": {},
    }
    primaries = [(t["id"], next(q["key"] for q in t["queries"] if q["primary"])) for t in tasks.values()]
    n_primary = len(primaries)

    for s in systems:
        srows = [r for r in rows if r["system"] == s]
        m: dict[str, Any] = {}
        m["primary"] = _rate(sum(ok(t, q, s) for t, q in primaries), n_primary)
        m["valid_primary"] = sum(
            1 for t, q in primaries if (r := present(t, q, s)) and r["status"] in ("answer", "uncertain")
        )
        fam: dict[str, list[bool]] = defaultdict(list)
        for t, q in primaries:
            fam[tasks[t]["family"]].append(ok(t, q, s))
        m["by_family"] = {f: _rate(sum(v), len(v)) for f, v in sorted(fam.items())}

        comp = [t for t in tasks.values() if t["family"] == "composition"]
        by_sub: dict[str, list[bool]] = defaultdict(list)
        by_cond: dict[str, list[bool]] = defaultdict(list)
        for t in comp:
            v = ok(t["id"], "test", s)
            by_sub[t["subtype"]].append(v)
            if t.get("condition"):
                by_cond[t["condition"]].append(v)
        m["composition"] = {
            "by_depth": {k: _rate(sum(v), len(v)) for k, v in sorted(by_sub.items())},
            "by_condition": {k: _rate(sum(v), len(v)) for k, v in sorted(by_cond.items())},
        }

        shift = [t for t in tasks.values() if t["family"] == "shift"]
        ref = [ok(t["id"], "ref", s) for t in shift]
        big = [ok(t["id"], "shift", s) for t in shift]
        m["shift"] = {
            "matched": _rate(sum(ref), len(ref)),
            "shifted": _rate(sum(big), len(big)),
            "delta_pp": round(100 * (sum(big) - sum(ref)) / len(shift), 1) if shift else None,
        }

        amb = [t for t in tasks.values() if t["family"] == "ambiguity"]
        init = [present(t["id"], "initial", s) for t in amb]
        recognised = sum(1 for r in init if r and r["response_status"] == "insufficient_information")
        answerable = [
            (t["id"], q["key"]) for t in tasks.values() for q in t["queries"] if q["expected"] is not None
        ]
        false_abst = sum(
            1
            for tid, qk in answerable
            if (r := present(tid, qk, s)) and r["response_status"] == "insufficient_information"
        )
        m["ambiguity"] = {
            "uncertainty_recognition": _rate(recognised, len(amb)),
            "revision_correct": _rate(sum(ok(t["id"], "revision", s) for t in amb), len(amb)),
            "transfer_correct": _rate(sum(ok(t["id"], "transfer", s) for t in amb), len(amb)),
            "false_abstention": _rate(false_abst, len(answerable)),
        }
        m["self_correction"] = "N/A — non observable : aucune seconde prédiction à preuves identiques"

        lat = [r["latency_ms"] for r in srows if r["latency_ms"]]
        usage: dict[str, int] = defaultdict(int)
        for r in srows:
            for k, v in json.loads(r["usage_json"] or "{}").items():
                usage[k] += int(v)
        statuses: dict[str, int] = defaultdict(int)
        for r in srows:
            statuses[r["status"]] += 1
        m["efficiency"] = {
            "median_latency_ms": int(statistics.median(lat)) if lat else None,
            "model_calls": sum(r["model_calls"] for r in srows),
            "tool_calls": sum(r["tool_calls"] for r in srows),
            "usage": dict(usage),
            "statuses": dict(statuses),
        }
        m["models"] = sorted({r["model"] for r in srows if r["model"]})
        out["systems"][s] = m

    if "agent" in systems and "reasoning" in systems:
        w = lo = both = neither = 0
        for t, q in primaries:
            ag, rs = ok(t, q, "agent"), ok(t, q, "reasoning")
            if ag and not rs:
                w += 1
            elif rs and not ag:
                lo += 1
            elif ag and rs:
                both += 1
            else:
                neither += 1
        out["tool_effect"] = {
            "comparison": "Augmented Agent vs Reasoning LLM (même modèle, avec / sans vérificateur), réponse principale",
            "wins": w,
            "losses": lo,
            "ties_both_correct": both,
            "ties_both_wrong": neither,
            "difference_pp": round(100 * (w - lo) / n_primary, 1) if n_primary else None,
            "exact_sign_test_p": sign_test_p(w, lo),
        }
    return out
