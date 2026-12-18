"""Benchmark: hand-calculated scoring fixture, transactional resume, budget stop, live preflight, dry run."""

import json

import pytest
from conftest import make_settings

from app.benchmark.manifest import build_manifest, save_manifest
from app.benchmark.results import export_run, scored
from app.benchmark.runner import BenchmarkError, BenchmarkRunner, estimate
from app.benchmark.scoring import score, sign_test_p, wilson
from app.storage.db import Database

# ------------------------------------------------------------ hand-calculated fixture
MINI = {
    "hash": "h",
    "seed": 0,
    "count": 4,
    "family_counts": {"induction": 1, "composition": 1, "ambiguity": 1, "shift": 1},
    "tasks": [
        {
            "id": "i1",
            "family": "induction",
            "subtype": "single",
            "condition": None,
            "queries": [{"key": "test", "primary": True, "expected": [[1]]}],
        },
        {
            "id": "c1",
            "family": "composition",
            "subtype": "two_step",
            "condition": "infer_composed",
            "queries": [{"key": "test", "primary": True, "expected": [[1]]}],
        },
        {
            "id": "a1",
            "family": "ambiguity",
            "subtype": "color_target",
            "condition": None,
            "queries": [
                {"key": "initial", "primary": False, "expected": None},
                {"key": "revision", "primary": False, "expected": [[1]]},
                {"key": "transfer", "primary": True, "expected": [[1]]},
            ],
        },
        {
            "id": "s1",
            "family": "shift",
            "subtype": "5x5->7x7",
            "condition": None,
            "queries": [
                {"key": "ref", "primary": False, "expected": [[1]]},
                {"key": "shift", "primary": True, "expected": [[1]]},
            ],
        },
    ],
}


def row(task, q, system, correct, status="answer", rs="answer", latency=100, usage=None):
    return {
        "task_id": task,
        "query_key": q,
        "system": system,
        "correct": correct,
        "status": status,
        "response_status": rs,
        "latency_ms": latency,
        "usage_json": json.dumps(usage or {"input_tokens": 10, "output_tokens": 2}),
        "model_calls": 1,
        "tool_calls": 1 if system == "agent" else 0,
        "model": f"m-{system}",
    }


def test_scoring_matches_hand_calculation():
    rows = [
        # reasoning: induction ✓, composition ✗, transfer ✓, shift ✗ (ref ✓), initial answered (not abstained)
        row("i1", "test", "reasoning", True),
        row("c1", "test", "reasoning", False),
        row("a1", "initial", "reasoning", None),
        row("a1", "revision", "reasoning", True),
        row("a1", "transfer", "reasoning", True),
        row("s1", "ref", "reasoning", True),
        row("s1", "shift", "reasoning", False),
        # agent: induction ✓, composition ✓, transfer ✗ (false abstention), shift ✓, initial abstained (recognised)
        row("i1", "test", "agent", True),
        row("c1", "test", "agent", True),
        row("a1", "initial", "agent", None, "uncertain", "insufficient_information"),
        row("a1", "revision", "agent", True),
        row("a1", "transfer", "agent", False, "uncertain", "insufficient_information"),
        row("s1", "ref", "agent", True),
        row("s1", "shift", "agent", True),
        # standard: only one record, timed out -> every missing prediction counts as not correct
        row("i1", "test", "standard", False, "timeout", None, latency=None),
    ]
    out = score(MINI, rows, "live")
    r, a, s = out["systems"]["reasoning"], out["systems"]["agent"], out["systems"]["standard"]
    assert (r["primary"]["k"], r["primary"]["n"], r["primary"]["pct"]) == (2, 4, 50.0)
    assert (a["primary"]["k"], a["primary"]["pct"]) == (3, 75.0)
    assert (s["primary"]["k"], s["primary"]["n"], s["valid_primary"]) == (0, 4, 0)  # denominator fixed at 4
    assert r["shift"] == {
        "matched": r["shift"]["matched"],
        "shifted": r["shift"]["shifted"],
        "delta_pp": -100.0,
    }
    assert a["shift"]["delta_pp"] == 0.0
    assert (
        a["ambiguity"]["uncertainty_recognition"]["k"] == 1
        and r["ambiguity"]["uncertainty_recognition"]["k"] == 0
    )
    # answerable queries = 6 (all but 'initial'); agent abstained on 1 of them
    assert a["ambiguity"]["false_abstention"]["k"] == 1 and a["ambiguity"]["false_abstention"]["n"] == 6
    assert a["composition"]["by_condition"]["infer_composed"]["pct"] == 100.0
    te = out["tool_effect"]
    # primary: i1 both ✓; c1 agent only (win); a1 reasoning only (loss); s1 agent only (win)
    assert (te["wins"], te["losses"], te["ties_both_correct"], te["ties_both_wrong"]) == (2, 1, 1, 0)
    assert te["difference_pp"] == 25.0
    assert te["exact_sign_test_p"] == 1.0
    assert r["efficiency"]["usage"] == {"input_tokens": 70, "output_tokens": 14}
    assert s["efficiency"]["median_latency_ms"] is None
    assert out["scientificUse"] is True and score(MINI, rows, "simulation")["scientificUse"] is False
    assert r["self_correction"].startswith("N/A")


def test_wilson_and_sign_test():
    assert wilson(0, 0) is None
    lo, hi = wilson(50, 100)
    assert 40.0 <= lo <= 40.5 and 59.5 <= hi <= 60.0
    assert sign_test_p(0, 0) is None
    assert sign_test_p(8, 0) == 0.0078


# ------------------------------------------------------------ runner over a real manifest
@pytest.fixture
def bench(tmp_path):
    m = build_manifest(11, 8)
    path = tmp_path / "manifest.json"
    save_manifest(m, path)
    return m, path


async def _db(tmp_path):
    db = Database(f"sqlite+aiosqlite:///{tmp_path / 'b.db'}")
    await db.create_all()
    return db


async def test_dry_run_completes_and_is_labelled(tmp_path, bench):
    m, path = bench
    s = make_settings(tmp_path, 1)
    db = await _db(tmp_path)
    runner = BenchmarkRunner(db, s)
    rid = await runner.create(path, "simulation")
    res = await runner.run(rid, concurrency=8)
    assert (
        res["status"] == "completed"
        and res["done"] == res["total"] == sum(len(t["queries"]) for t in m["tasks"]) * 3
    )
    sc = await scored(db, rid)
    assert sc["complete"] and sc["label"].startswith("Simulation") and sc["scientificUse"] is False
    files = await export_run(db, rid, tmp_path / "out")
    assert all(f.exists() for f in files)
    await db.dispose()


async def test_live_run_with_budget_stop_and_resume(tmp_path, bench, fake_provider):
    m, path = bench
    total = sum(len(t["queries"]) for t in m["tasks"]) * 3
    s = make_settings(
        tmp_path,
        1,
        ai_mode="live",
        standard_base_url=fake_provider,
        standard_model="fake-solver",
        reasoning_base_url=fake_provider,
        reasoning_model="fake-solver",
        max_provider_requests=10,
    )
    db = await _db(tmp_path)
    runner = BenchmarkRunner(db, s)
    rid = await runner.create(path, "live", run_id="live-test")
    with pytest.raises(BenchmarkError):
        await runner.run(rid)  # no --confirm-spend
    res = await runner.run(rid, confirm=True, concurrency=1)
    assert res["status"] == "paused" and res["reason"] == "budget ceiling reached"
    assert res["budget"]["requests_used"] <= 10
    first_done = res["done"]
    assert 0 < first_done < total
    # Raise the ceiling and resume: completed records are never re-sent.
    s2 = make_settings(
        tmp_path,
        1,
        ai_mode="live",
        standard_base_url=fake_provider,
        standard_model="fake-solver",
        reasoning_base_url=fake_provider,
        reasoning_model="fake-solver",
        max_provider_requests=1000,
    )
    res2 = await BenchmarkRunner(db, s2).run(rid, confirm=True, concurrency=4)
    assert res2["status"] == "completed" and res2["done"] == total
    sc = await scored(db, rid)
    assert sc["records"] == total and sc["scientificUse"] is True
    # The exhaustive fake solver gets every unambiguous single-rule task right.
    ind = sc["systems"]["standard"]["by_family"]["induction"]
    assert ind["k"] == ind["n"]
    await db.dispose()


def test_live_preflight_refuses_without_configuration(tmp_path):
    s = make_settings(tmp_path, 1, ai_mode="simulation")
    r = BenchmarkRunner(None, s)  # type: ignore[arg-type]
    with pytest.raises(BenchmarkError, match="AI_MODE=live"):
        r.preflight("live", ("standard",), True)
    s = make_settings(tmp_path, 1, ai_mode="live")
    with pytest.raises(BenchmarkError, match="Configuration"):
        BenchmarkRunner(None, s).preflight("live", ("standard",), True)  # type: ignore[arg-type]


def test_estimate_is_offline(bench):
    m, _ = bench
    e = estimate(m)
    assert e["predictions"] == sum(len(t["queries"]) for t in m["tasks"]) * 3
    assert e["max_requests"] > e["min_requests"]


async def test_disagreement_detail(tmp_path, bench):
    from app.benchmark.results import disagreements, prediction_detail

    m, path = bench
    s = make_settings(tmp_path, 1)
    db = await _db(tmp_path)
    runner = BenchmarkRunner(db, s)
    rid = await runner.create(path, "simulation")
    await runner.run(rid, concurrency=8)
    items = await disagreements(db, rid)
    t = m["tasks"][0]
    q = t["queries"][0]["key"]
    d = await prediction_detail(db, rid, t["id"], q)
    assert set(d["systems"]) == {"standard", "reasoning", "agent"}
    assert d["evidence"]["test_input"] and "expected" not in d["evidence"]
    for sysd in d["systems"].values():
        if sysd["grid"] is not None and d["expected"] is not None and sysd["mismatchedCells"] is not None:
            assert (sysd["mismatchedCells"] == []) == bool(sysd["correct"])
    for it in items:
        assert len({v["correct"] for v in it["systems"].values() if v["correct"] is not None}) == 2
    await db.dispose()
