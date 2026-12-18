"""Benchmark command line.

python -m app.benchmark plan --seed 42 --count 100
python -m app.benchmark dry-run --seed 42 --count 100          (simulation, no network)
python -m app.benchmark live --run-id R --seed 42 --count 100 --confirm-spend
python -m app.benchmark resume R [--confirm-spend]
python -m app.benchmark cancel R
python -m app.benchmark score R
python -m app.benchmark export R [--out DIR]
python -m app.benchmark list
"""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
import sys
from pathlib import Path

from ..config import get_settings
from ..storage.db import Database
from .results import export_run, list_runs, scored
from .runner import BenchmarkError, BenchmarkRunner, manifest_path, plan


def _progress(done: int, total: int, r: dict, status: str) -> None:
    sys.stderr.write(f"\r[{done}/{total}] {r['task_id']} {r['query_key']} {r['system']}: {status}        ")
    sys.stderr.flush()


async def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.benchmark")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--count", type=int, default=100)
    d = sub.add_parser("dry-run")
    d.add_argument("--seed", type=int, default=42)
    d.add_argument("--count", type=int, default=100)
    lv = sub.add_parser("live")
    lv.add_argument("--run-id", required=True)
    lv.add_argument("--seed", type=int, default=42)
    lv.add_argument("--count", type=int, default=100)
    lv.add_argument("--confirm-spend", action="store_true")
    lv.add_argument("--concurrency", type=int, default=4)
    r = sub.add_parser("resume")
    r.add_argument("run_id")
    r.add_argument("--confirm-spend", action="store_true")
    r.add_argument("--concurrency", type=int, default=4)
    for name in ("cancel", "score"):
        sub.add_parser(name).add_argument("run_id")
    e = sub.add_parser("export")
    e.add_argument("run_id")
    e.add_argument("--out", default="")
    sub.add_parser("list")
    a = ap.parse_args(argv)

    s = get_settings()
    if a.cmd == "plan":
        print(json.dumps(plan(s, a.seed, a.count), indent=1, ensure_ascii=False))
        return 0
    db = Database(s.database_url)
    await db.migrate()
    runner = BenchmarkRunner(db, s)
    loop = asyncio.get_running_loop()
    try:
        loop.add_signal_handler(signal.SIGINT, runner.cancel)
        loop.add_signal_handler(signal.SIGTERM, runner.cancel)
    except NotImplementedError:  # pragma: no cover (Windows)
        pass
    try:
        if a.cmd == "dry-run":
            info = plan(s, a.seed, a.count)
            rid = await runner.create(Path(info["path"]), "simulation")
            res = await runner.run(rid, concurrency=16, progress=_progress)
            sys.stderr.write("\n")
            sc = await scored(db, rid)
            print(
                json.dumps(
                    {
                        "run": res,
                        "label": sc["label"],
                        "records": sc["records"],
                        "expected": sc["expected_records"],
                    },
                    indent=1,
                    ensure_ascii=False,
                )
            )
        elif a.cmd == "live":
            mp = manifest_path(s, a.seed, a.count)
            if not mp.exists():
                plan(s, a.seed, a.count)
            runner.preflight("live", ("standard", "reasoning", "agent"), a.confirm_spend)
            try:
                await runner.create(mp, "live", run_id=a.run_id)
            except BenchmarkError as err:
                if "already exists" not in str(err):
                    raise
            res = await runner.run(
                a.run_id, confirm=a.confirm_spend, concurrency=a.concurrency, progress=_progress
            )
            sys.stderr.write("\n")
            print(json.dumps(res, indent=1, ensure_ascii=False))
        elif a.cmd == "resume":
            res = await runner.run(
                a.run_id, confirm=a.confirm_spend, concurrency=a.concurrency, progress=_progress
            )
            sys.stderr.write("\n")
            print(json.dumps(res, indent=1, ensure_ascii=False))
        elif a.cmd == "cancel":
            await runner.cancel_run(a.run_id)
            print(f"run {a.run_id} cancelled")
        elif a.cmd == "score":
            print(json.dumps(await scored(db, a.run_id), indent=1, ensure_ascii=False))
        elif a.cmd == "export":
            out = Path(a.out) if a.out else Path(s.data_dir) / "exports"
            for f in await export_run(db, a.run_id, out):
                print(f)
        elif a.cmd == "list":
            for run in await list_runs(db):
                print(f"{run['id']:40s} {run['mode']:10s} {run['status']:10s} requests={run['requestsUsed']}")
    except BenchmarkError as err:
        print(f"erreur : {err}", file=sys.stderr)
        return 2
    finally:
        await db.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
