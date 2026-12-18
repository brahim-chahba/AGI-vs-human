"""Load stored benchmark records, score them and export (JSON / CSV)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..research.export import to_csv
from ..storage.db import Database
from ..storage.models import BenchPrediction, BenchRun
from .manifest import load_manifest
from .scoring import score

PRED_COLUMNS = [
    "run_id",
    "task_id",
    "family",
    "query_key",
    "system",
    "primary",
    "status",
    "response_status",
    "correct",
    "on_time",
    "confidence",
    "latency_ms",
    "model_calls",
    "tool_calls",
    "usage_json",
    "source_mode",
    "provider",
    "model",
    "prompt_hash",
    "error",
]


def run_dict(r: BenchRun) -> dict[str, Any]:
    return {
        "id": r.id,
        "mode": r.mode,
        "status": r.status,
        "stopReason": r.stop_reason,
        "seed": r.seed,
        "manifestHash": r.manifest_hash,
        "systems": json.loads(r.systems_json),
        "config": json.loads(r.config_json),
        "requestsUsed": r.requests_used,
        "costUsed": r.cost_used,
        "createdAt": r.created_at.isoformat(),
        "updatedAt": r.updated_at.isoformat(),
    }


async def list_runs(db: Database) -> list[dict[str, Any]]:
    async with db.session() as s:
        runs = (await s.execute(select(BenchRun).order_by(BenchRun.created_at.desc()))).scalars().all()
    return [run_dict(r) for r in runs]


async def load_rows(db: Database, run_id: str) -> tuple[BenchRun, list[dict[str, Any]]]:
    async with db.session() as s:
        run = await s.get(BenchRun, run_id)
        if run is None:
            raise KeyError(run_id)
        preds = (
            (await s.execute(select(BenchPrediction).where(BenchPrediction.run_id == run_id))).scalars().all()
        )
    rows = [{c: getattr(p, c) for c in PRED_COLUMNS + ["predicted_json", "trace_json"]} for p in preds]
    return run, rows


async def scored(db: Database, run_id: str) -> dict[str, Any]:
    run, rows = await load_rows(db, run_id)
    manifest = load_manifest(Path(run.manifest_path))
    res = score(manifest, rows, run.mode, tuple(json.loads(run.systems_json)))
    res["run"] = run_dict(run)
    res["complete"] = res["records"] == res["expected_records"]
    return res


async def disagreements(db: Database, run_id: str) -> list[dict[str, Any]]:
    """Queries where the systems' correctness differs (one right, another wrong)."""
    _run, rows = await load_rows(db, run_id)
    by: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        k = (r["task_id"], r["query_key"])
        d = by.setdefault(
            k,
            {
                "task_id": r["task_id"],
                "query_key": r["query_key"],
                "family": r["family"],
                "primary": r["primary"],
                "systems": {},
            },
        )
        d["systems"][r["system"]] = {"correct": r["correct"], "status": r["status"]}
    out = []
    for d in by.values():
        vals = {v["correct"] for v in d["systems"].values() if v["correct"] is not None}
        if len(vals) > 1:
            out.append(d)
    return sorted(out, key=lambda d: (d["task_id"], d["query_key"]))


async def prediction_detail(db: Database, run_id: str, task_id: str, query_key: str) -> dict[str, Any]:
    """Everything needed to inspect one query: visible evidence, expected grid, each system's grid and mismatches."""
    from ..engine.tasks import Task, public_view

    run, rows = await load_rows(db, run_id)
    manifest = load_manifest(Path(run.manifest_path))
    t = next((x for x in manifest["tasks"] if x["id"] == task_id), None)
    if t is None:
        raise KeyError(task_id)
    task = Task.from_json(t)
    q = task.query(query_key)
    expected = [list(r) for r in q.expected] if q.expected is not None else None
    systems = {}
    cfg = json.loads(run.config_json).get("systems", {})
    for r in rows:
        if r["task_id"] != task_id or r["query_key"] != query_key:
            continue
        grid = json.loads(r["predicted_json"]) if r["predicted_json"] else None
        mism = None
        if (
            grid is not None
            and expected is not None
            and len(grid) == len(expected)
            and all(len(a) == len(b) for a, b in zip(grid, expected, strict=True))
        ):
            mism = [[i, j] for i, row in enumerate(grid) for j, v in enumerate(row) if v != expected[i][j]]
        systems[r["system"]] = {
            "status": r["status"],
            "responseStatus": r["response_status"],
            "grid": grid,
            "correct": r["correct"],
            "mismatchedCells": mism,
            "confidence": r["confidence"],
            "latencyMs": r["latency_ms"],
            "modelCalls": r["model_calls"],
            "toolCalls": r["tool_calls"],
            "model": r["model"],
            "provider": r["provider"],
            "sourceMode": r["source_mode"],
            "error": r["error"],
            "config": cfg.get(r["system"]),
            "trace": json.loads(r["trace_json"] or "[]"),
        }
    return {
        "run": run_id,
        "task": {"id": task.id, "family": task.family, "subtype": task.subtype, "condition": task.condition},
        "query": {
            "key": q.key,
            "primary": q.primary,
            "intendedStatus": q.intended_status,
            "revises": q.revises,
        },
        "evidence": public_view(task, query_key),
        "expected": expected,
        "systems": systems,
    }


async def export_run(db: Database, run_id: str, out_dir: Path) -> list[Path]:
    run, rows = await load_rows(db, run_id)
    manifest = load_manifest(Path(run.manifest_path))
    summary = score(manifest, rows, run.mode, tuple(json.loads(run.systems_json)))
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = {
        "export_version": 1,
        "run": run_dict(run),
        "summary": summary,
        "manifest_hash": manifest["hash"],
        "predictions": rows,
    }
    pj = out_dir / f"benchmark-{run_id}.json"
    pj.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    pc = out_dir / f"benchmark-{run_id}-predictions.csv"
    pc.write_text(to_csv(rows, PRED_COLUMNS), encoding="utf-8")
    flat = []
    for s, m in summary["systems"].items():
        flat.append(
            {
                "system": s,
                "metric": "primary_exact_match",
                "k": m["primary"]["k"],
                "n": m["primary"]["n"],
                "pct": m["primary"]["pct"],
            }
        )
        for f, v in m["by_family"].items():
            flat.append({"system": s, "metric": f"family:{f}", "k": v["k"], "n": v["n"], "pct": v["pct"]})
    ps = out_dir / f"benchmark-{run_id}-summary.csv"
    ps.write_text(to_csv(flat, ["system", "metric", "k", "n", "pct"]), encoding="utf-8")
    pm = out_dir / f"benchmark-{run_id}-manifest.json"  # the frozen, machine-readable task manifest
    pm.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return [pj, pc, ps, pm]
