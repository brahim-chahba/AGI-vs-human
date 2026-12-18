"""Frozen, reproducible benchmark manifests (held-out split).

Default composition for COUNT=100:
  induction 30 · composition 30 (10 two-step, 10 three-step, 10 conditional)
  ambiguity 20 (10 colour targets, 10 size targets) · distribution shift 20 (10 to 7x7, 10 to 10x10)
Each AI system then makes 30 + 30 + 20*3 + 20*2 = 160 prediction records.
"""

from __future__ import annotations

import json
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

from ..engine.generators import (
    SINGLE_OPS,
    GenerationError,
    gen_ambiguity,
    gen_composition,
    gen_conditional,
    gen_induction,
    gen_shift,
    pick_programs,
    rng_for,
)
from ..engine.grid import Grid, sha256
from ..engine.packs import fixture_tasks
from ..engine.tasks import ENGINE_VERSION, Task

MANIFEST_VERSION = 1
SYSTEMS = ("standard", "reasoning", "agent")


def git_revision() -> str:
    try:
        out = subprocess.run(  # noqa: S603
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            cwd=Path(__file__).parent,
        )
        return out.stdout.strip() or "unversioned"
    except (OSError, subprocess.SubprocessError):
        return "unversioned"


def family_counts(count: int) -> dict[str, int]:
    if count == 100:
        return {"induction": 30, "composition": 30, "ambiguity": 20, "shift": 20}
    if count < 4:
        raise ValueError("COUNT must be at least 4 (one task per family)")
    base = {"induction": 0.3, "composition": 0.3, "ambiguity": 0.2, "shift": 0.2}
    out = {k: max(1, int(round(v * count))) for k, v in base.items()}
    diff = count - sum(out.values())
    out["induction"] += diff
    return out


def _forbidden_grids() -> set[Grid]:
    grids: set[Grid] = set()
    for t in fixture_tasks().values():
        for e in t.examples:
            grids.add(e.input)
            grids.add(e.output)
        for q in t.queries:
            grids.add(q.input)
    return grids


def build_manifest(seed: int, count: int = 100) -> dict[str, Any]:
    counts = family_counts(count)
    rng = rng_for("manifest", seed)
    forbidden = _forbidden_grids()
    used_queries: set[Grid] = set()
    hashes: set[str] = set()
    tasks: list[Task] = []
    rejections: Counter[str] = Counter()

    def accept(t: Task) -> bool:
        h = t.content_hash()
        q_inputs = [q.input for q in t.queries]
        if h in hashes:
            rejections["duplicate_content"] += 1
            return False
        if any(g in forbidden for g in q_inputs) or any(e.input in forbidden for e in t.examples):
            rejections["overlaps_rehearsal"] += 1
            return False
        if any(g in used_queries for g in q_inputs):
            rejections["duplicate_query"] += 1
            return False
        hashes.add(h)
        used_queries.update(q_inputs)
        tasks.append(t)
        return True

    idx = 0

    def next_index() -> int:
        nonlocal idx
        idx += 1
        return idx

    # Induction: cycle through every registered operation, counterbalanced sizes.
    ops = list(SINGLE_OPS)
    rng.shuffle(ops)
    sizes = [5, 7, 5, 6]
    k = 0
    while sum(t.family == "induction" for t in tasks) < counts["induction"]:
        op = ops[k % len(ops)]
        n = sizes[k % len(sizes)]
        k += 1
        try:
            accept(gen_induction(seed, next_index(), op, n=n))
        except GenerationError:
            rejections["induction_generation"] += 1
        if k > counts["induction"] * 6:
            raise GenerationError("induction quota not reachable")

    # Composition: two-step, three-step (recombine vs infer) and conditional.
    c_total = counts["composition"]
    n_two = c_total // 3 + (c_total % 3 > 0)
    n_three = c_total // 3 + (c_total % 3 > 1)
    n_cond = c_total - n_two - n_three
    for length, quota in ((2, n_two), (3, n_three)):
        progs = pick_programs(rng, length, "benchmark", quota)
        made = 0
        for p in progs:
            if made >= quota:
                break
            cond = "recombine_skills" if made % 2 == 0 else "infer_composed"
            try:
                if accept(gen_composition(seed, next_index(), p, cond, n=5 if made % 3 else 6)):
                    made += 1
            except GenerationError:
                rejections[f"composition{length}_generation"] += 1
        if made < quota:
            raise GenerationError(f"composition length {length}: quota not reachable")
    made = 0
    tries = 0
    while made < n_cond:
        tries += 1
        if tries > n_cond * 8:
            raise GenerationError("conditional quota not reachable")
        try:
            if accept(gen_conditional(seed, next_index())):
                made += 1
        except GenerationError:
            rejections["conditional_generation"] += 1

    # Ambiguity: half colour targets, half size targets.
    a_total = counts["ambiguity"]
    targets: list[str] = []
    for i in range(a_total):
        if i % 2 == 0:
            targets.append(f"keep_{(i // 2) % 4 + 1}")
        else:
            targets.append("keep_smallest" if (i // 2) % 2 == 0 else "keep_largest")
    for tg in targets:
        for _ in range(6):
            try:
                if accept(gen_ambiguity(seed, next_index(), tg)):
                    break
            except GenerationError:
                rejections["ambiguity_generation"] += 1
        else:
            raise GenerationError(f"ambiguity {tg}: quota not reachable")

    # Distribution shift: 5x5 demonstrations, matched 5x5 query and a 7x7 or 10x10 query.
    shift_ops = [o for o in SINGLE_OPS if not o.startswith("shift_")]
    rng.shuffle(shift_ops)
    s_total = counts["shift"]
    made = 0
    j = 0
    while made < s_total:
        if j > s_total * 6:
            raise GenerationError("shift quota not reachable")
        big = 7 if made % 2 == 0 else 10
        prog: tuple[str, ...] = (shift_ops[j % len(shift_ops)],)
        j += 1
        try:
            if accept(gen_shift(seed, next_index(), prog, big)):
                made += 1
        except GenerationError:
            rejections["shift_generation"] += 1

    # Stable task ids in manifest order.
    out_tasks = []
    for i, t in enumerate(tasks, start=1):
        t.id = f"bt-{seed}-{i:03d}-{t.family}"
        out_tasks.append(t.to_json())
    body = {
        "manifest_version": MANIFEST_VERSION,
        "engine_version": ENGINE_VERSION,
        "seed": seed,
        "count": count,
        "split": "benchmark",
        "held_out": "composition/rule combinations from the 'benchmark' split; live packs use the 'live' split",
        "family_counts": dict(Counter(t["family"] for t in out_tasks)),
        "generation_rejections": dict(rejections),
        "tasks": out_tasks,
    }
    body["hash"] = sha256({"seed": seed, "count": count, "engine": ENGINE_VERSION, "tasks": out_tasks})
    body["git_revision"] = git_revision()
    return body


def prediction_schedule(manifest: dict[str, Any], systems: tuple[str, ...] = SYSTEMS) -> list[dict[str, Any]]:
    """Every (task, query, system) prediction record the run must produce."""
    out = []
    for t in manifest["tasks"]:
        for q in t["queries"]:
            for s in systems:
                out.append(
                    {
                        "task_id": t["id"],
                        "family": t["family"],
                        "query_key": q["key"],
                        "system": s,
                        "primary": bool(q["primary"]),
                    }
                )
    return out


def save_manifest(manifest: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")


def load_manifest(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    body = {k: data[k] for k in ("seed", "count")}
    expect = sha256({**body, "engine": data["engine_version"], "tasks": data["tasks"]})
    if expect != data["hash"]:
        raise ValueError("manifest hash mismatch: the frozen manifest was modified")
    return data
