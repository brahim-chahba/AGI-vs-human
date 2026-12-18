"""Automated benchmark runs over a frozen manifest (full-grid answers).

Every (task, query, system) prediction is written in its own transaction, so a run
can stop at any point (budget, Ctrl-C, crash) and `resume` continues exactly where
it stopped without re-sending completed requests. Live runs need AI_MODE=live,
configured keys, request and/or cost ceilings, and an explicit confirmation.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..ai.base import SYSTEMS, ProviderError
from ..ai.budget import Budget, load_price_table
from ..ai.factory import config_problem, make_provider, provider_config
from ..ai.prompts import system_prompt, user_prompt
from ..ai.replay import ReplayStore
from ..ai.runner import predict
from ..config import Settings
from ..engine.grid import sha256
from ..engine.tasks import Task, public_view
from ..storage.db import Database
from ..storage.models import BenchPrediction, BenchRun
from .manifest import build_manifest, load_manifest, prediction_schedule, save_manifest

TIME_LIMIT_S = {"standard": 60.0, "reasoning": 180.0, "agent": 240.0}


class BenchmarkError(RuntimeError):
    pass


def manifest_path(s: Settings, seed: int, count: int) -> Path:
    return Path(s.data_dir) / "benchmarks" / f"manifest-{seed}-{count}.json"


def plan(s: Settings, seed: int, count: int) -> dict[str, Any]:
    """Generate and freeze a manifest; no network, no provider calls."""
    path = manifest_path(s, seed, count)
    if path.exists():
        m = load_manifest(path)
    else:
        m = build_manifest(seed, count)
        save_manifest(m, path)
    return {
        "path": str(path),
        "hash": m["hash"],
        "family_counts": m["family_counts"],
        "estimate": estimate(m),
    }


def estimate(
    m: dict[str, Any], systems: tuple[str, ...] = SYSTEMS, max_tool_calls: int = 4
) -> dict[str, Any]:
    """Preflight usage estimate from prompt sizes (≈4 characters per token). Not a measurement."""
    sched = prediction_schedule(m, systems)
    tasks = {t["id"]: Task.from_json(t) for t in m["tasks"]}
    chars = 0
    for r in sched:
        pv = public_view(tasks[r["task_id"]], r["query_key"])
        chars += len(user_prompt(pv, "grid")) + len(
            system_prompt("grid", r["system"] == "agent", max_tool_calls)
        )
    per_system = {s: sum(1 for r in sched if r["system"] == s) for s in systems}
    max_requests = sum(n * (2 if s != "agent" else max_tool_calls + 2) for s, n in per_system.items())
    return {
        "predictions": len(sched),
        "per_system": per_system,
        "min_requests": len(sched),
        "max_requests": max_requests,
        "approx_input_tokens_first_turn": chars // 4,
        "note": "Estimation indicative (≈4 caractères par jeton, hors raisonnement et sorties) ; aucun appel effectué.",
    }


def _now() -> datetime:
    return datetime.now(UTC)


class BenchmarkRunner:
    def __init__(self, db: Database, s: Settings, transport: Any = None):
        self.db = db
        self.s = s
        self.transport = transport
        self._cancel = asyncio.Event()

    def cancel(self) -> None:
        self._cancel.set()

    async def create(
        self, manifest_file: Path, mode: str, systems: tuple[str, ...] = SYSTEMS, run_id: str | None = None
    ) -> str:
        if mode not in ("live", "replay", "simulation"):
            raise BenchmarkError("mode must be live, replay or simulation")
        m = load_manifest(manifest_file)
        rid = run_id or f"{mode}-{m['seed']}-{uuid.uuid4().hex[:8]}"
        cfg = {
            "systems": {
                sys_: {"provider": "simulation", "model": f"simulation-{sys_}"}
                if mode == "simulation"
                else {k: v for k, v in provider_config(self.s, sys_).items() if k != "api_key"}
                for sys_ in systems
            },
            "max_tool_calls": self.s.max_tool_calls,
            "model_timeout_seconds": self.s.model_timeout_seconds,
            "time_limit_seconds": TIME_LIMIT_S,
            "max_provider_requests": self.s.max_provider_requests,
            "max_run_cost": self.s.max_run_cost,
            "price_table": str(self.s.price_table_path or ""),
            "engine_version": m["engine_version"],
            "git_revision": m.get("git_revision"),
        }
        async with self.db.session() as sess:
            if await sess.get(BenchRun, rid) is not None:
                raise BenchmarkError(f"run {rid} already exists")
            sess.add(
                BenchRun(
                    id=rid,
                    manifest_hash=m["hash"],
                    manifest_path=str(manifest_file),
                    seed=m["seed"],
                    mode=mode,
                    systems_json=json.dumps(list(systems)),
                    config_json=json.dumps(cfg),
                    status="planned",
                    created_at=_now(),
                    updated_at=_now(),
                )
            )
            await sess.commit()
        return rid

    def preflight(self, mode: str, systems: tuple[str, ...], confirm: bool) -> None:
        if mode != "live":
            return
        if self.s.ai_mode != "live":
            raise BenchmarkError("Un run live exige AI_MODE=live.")
        problems = [p for p in (config_problem(self.s, sys_) for sys_ in systems) if p]
        if problems:
            raise BenchmarkError("Configuration incomplète : " + " ; ".join(problems))
        if not self.s.max_provider_requests and self.s.max_run_cost is None:
            raise BenchmarkError(
                "Un plafond (MAX_PROVIDER_REQUESTS ou MAX_RUN_COST) est obligatoire pour un run live."
            )
        if not confirm:
            raise BenchmarkError(
                "Run live non confirmé : relancez avec --confirm-spend (appels facturables)."
            )

    async def run(
        self, run_id: str, *, confirm: bool = False, concurrency: int = 4, progress: Any = None
    ) -> dict[str, Any]:
        async with self.db.session() as sess:
            run = await sess.get(BenchRun, run_id)
            if run is None:
                raise BenchmarkError(f"unknown run {run_id}")
            if run.status in ("completed", "cancelled"):
                raise BenchmarkError(f"run {run_id} is {run.status}")
            done_rows = (
                (await sess.execute(select(BenchPrediction).where(BenchPrediction.run_id == run_id)))
                .scalars()
                .all()
            )
        systems = tuple(json.loads(run.systems_json))
        self.preflight(run.mode, systems, confirm)
        m = load_manifest(Path(run.manifest_path))
        if m["hash"] != run.manifest_hash:
            raise BenchmarkError("manifest changed since the run was created")
        tasks = {t["id"]: Task.from_json(t) for t in m["tasks"]}
        done = {(r.task_id, r.query_key, r.system): r for r in done_rows}
        schedule = prediction_schedule(m, systems)
        todo = [r for r in schedule if (r["task_id"], r["query_key"], r["system"]) not in done]

        budget = Budget(
            self.s.max_provider_requests, self.s.max_run_cost, load_price_table(self.s.price_table_path)
        )
        budget.requests_used = run.requests_used or 0
        if run.cost_used is not None and self.s.max_run_cost is not None:
            budget.cost_used = run.cost_used
        store = ReplayStore(self.s.replay_dir)
        providers: dict[str, Any] = {}  # a Provider, or the ProviderError explaining why it is unavailable
        for sys_ in systems:
            try:
                providers[sys_] = make_provider(
                    self.s,
                    sys_,
                    run.mode,
                    replay_store=store,
                    record_file=f"bench-{run_id}.jsonl" if run.mode == "live" else None,
                    sim_speed=0.0,
                    transport=self.transport,
                )
            except ProviderError as e:
                providers[sys_] = e
        await self._set_status(run_id, "running", None, budget)

        # Revision queries see the same system's own earlier answer: order within a task matters.
        by_task: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for r in todo:
            by_task.setdefault((r["task_id"], r["system"]), []).append(r)
        sem = asyncio.Semaphore(max(1, concurrency))
        stop_reason: list[str] = []
        counter = {"done": len(schedule) - len(todo), "total": len(schedule)}

        async def one_chain(items: list[dict[str, Any]]) -> None:
            for r in items:
                if self._cancel.is_set() or stop_reason:
                    return
                async with sem:
                    status = await self._predict_one(
                        run_id, run.mode, tasks[r["task_id"]], r, providers[r["system"]], budget, done
                    )
                counter["done"] += 1
                if progress:
                    progress(counter["done"], counter["total"], r, status)
                if status == "budget_exhausted":
                    stop_reason.append("budget")
                    return

        await asyncio.gather(*(one_chain(v) for v in by_task.values()))
        remaining = len(schedule) - counter["done"]
        if self._cancel.is_set():
            final, reason = "paused", "interrupted by operator"
        elif stop_reason:
            final, reason = "paused", "budget ceiling reached"
        elif remaining == 0:
            final, reason = "completed", None
        else:
            final, reason = "paused", f"{remaining} predictions remaining"
        await self._set_status(run_id, final, reason, budget)
        return {
            "run": run_id,
            "status": final,
            "reason": reason,
            "done": counter["done"],
            "total": counter["total"],
            "budget": budget.snapshot(),
        }

    async def _predict_one(
        self, run_id: str, mode: str, task: Task, r: dict[str, Any], provider: Any, budget: Budget, done: dict
    ) -> str:
        q = task.query(r["query_key"])
        payload = public_view(task, r["query_key"])
        if q.revises:
            prev = done.get((task.id, q.revises, r["system"]))
            if prev is not None and prev.response_status:
                payload["previous_answer"] = {
                    "status": prev.response_status,
                    "grid": json.loads(prev.predicted_json) if prev.predicted_json else None,
                }
            payload["new_example_index"] = len(q.visible)
        if isinstance(provider, ProviderError):
            out_status, outcome = "unavailable", None
        else:
            outcome = await predict(
                provider,
                r["system"],
                payload,
                "grid",
                time_limit=TIME_LIMIT_S[r["system"]],
                model_timeout=max(self.s.model_timeout_seconds, 30.0),
                budget=budget if mode == "live" else None,
                max_tool_calls=self.s.max_tool_calls,
            )
            out_status = outcome.status
        if out_status == "budget_exhausted":
            return out_status  # nothing was sent: the record stays pending for `resume`
        grid = outcome.grid if outcome else None
        correct = None
        if q.expected is not None:
            correct = grid is not None and [list(x) for x in q.expected] == grid
        row = BenchPrediction(
            run_id=run_id,
            task_id=task.id,
            family=task.family,
            query_key=q.key,
            system=r["system"],
            primary=q.primary,
            status=out_status,
            response_status=outcome.response_status if outcome else None,
            predicted_json=json.dumps(grid) if grid is not None else None,
            correct=correct,
            on_time=out_status in ("answer", "uncertain"),
            confidence=outcome.confidence if outcome else None,
            latency_ms=outcome.latency_ms if outcome else None,
            usage_json=json.dumps(outcome.usage() if outcome else {}),
            model_calls=outcome.model_calls if outcome else 0,
            tool_calls=outcome.tool_calls if outcome else 0,
            error=str(outcome.error if outcome else provider)[:500]
            if (outcome is None or outcome.error)
            else None,
            prompt_hash=sha256(payload),
            source_mode=mode,
            provider=getattr(provider, "provider_name", ""),
            model=getattr(provider, "model", ""),
            trace_json=json.dumps(outcome.trace if outcome else []),
            created_at=_now(),
        )
        async with self.db.session() as sess:
            sess.add(row)
            run = await sess.get(BenchRun, run_id)
            if run is not None:
                run.requests_used = budget.requests_used
                run.cost_used = budget.cost_used if budget.price_table else None
                run.updated_at = _now()
            await sess.commit()
        done[(task.id, q.key, r["system"])] = row
        return out_status

    async def _set_status(self, run_id: str, status: str, reason: str | None, budget: Budget) -> None:
        async with self.db.session() as sess:
            run = await sess.get(BenchRun, run_id)
            if run is None:
                return
            run.status = status
            run.stop_reason = reason
            run.requests_used = budget.requests_used
            run.cost_used = budget.cost_used if budget.price_table else None
            run.updated_at = _now()
            await sess.commit()

    async def cancel_run(self, run_id: str) -> None:
        async with self.db.session() as sess:
            run = await sess.get(BenchRun, run_id)
            if run is None:
                raise BenchmarkError(f"unknown run {run_id}")
            run.status = "cancelled"
            run.stop_reason = "cancelled by operator"
            run.updated_at = _now()
            await sess.commit()


def elapsed(t0: float) -> str:
    return f"{time.time() - t0:.1f}s"
