"""OPT-IN: one full classroom game with the real providers configured in the repository's .env.

Skipped unless LIVE_PROVIDER_TEST=1, so `make test` and CI never spend credits. It makes billable
requests (about 3 systems x 6 questions, capped by MAX_PROVIDER_REQUESTS) and uses the real question
windows (30/30/25/20/20/30 s), so an AI that answers late is recorded as late, as in class.

Evidence is written to data/live-runs/live-game-<timestamp>.json: per question and system, the status,
choice, correctness, latency, tool calls and token usage, plus the exact models and settings.

    LIVE_PROVIDER_TEST=1 uv run pytest -q -s tests/test_live_real_provider.py
"""

import json
import os
import sqlite3
import time
import uuid
from datetime import UTC, datetime

import pytest
from conftest import Host, Player

from app.config import REPO_DIR, Settings
from app.engine.packs import DEFAULT_WINDOWS

pytestmark = pytest.mark.skipif(
    os.environ.get("LIVE_PROVIDER_TEST") != "1", reason="billable: set LIVE_PROVIDER_TEST=1 to run"
)

PROVIDER_FIELDS = [
    "standard_provider",
    "standard_base_url",
    "standard_api_key",
    "standard_model",
    "standard_temperature",
    "standard_max_output_tokens",
    "reasoning_provider",
    "reasoning_base_url",
    "reasoning_api_key",
    "reasoning_model",
    "reasoning_effort",
    "reasoning_max_output_tokens",
    "max_tool_calls",
    "max_provider_requests",
    "max_run_cost",
    "price_table_path",
    "agent_time_limit_seconds",
]


def real_provider_settings() -> dict:
    s = Settings(_env_file=str(REPO_DIR / ".env"))  # type: ignore[call-arg]
    assert s.ai_mode == "live", "set AI_MODE=live in .env to run this test"
    out = {f: getattr(s, f) for f in PROVIDER_FIELDS if hasattr(s, f)}
    if hasattr(s, "model_timeout_seconds"):
        out["model_timeout_seconds"] = s.model_timeout_seconds
    return out


def test_full_game_with_real_providers(app_factory):
    cfg = real_provider_settings()
    app = app_factory(ai_mode="live", countdown_seconds=1.0, results_delay_seconds=0.5, **cfg)
    host = Host(app)
    ready = host.c.get("/api/host/readiness").json()["checks"]
    for system in ("standard", "reasoning", "agent"):
        assert ready[system]["ok"] is True, ready[system]

    r = host.c.post(
        "/api/sessions",
        json={"packId": "rehearsal-v1", "aiMode": "live", "windows": DEFAULT_WINDOWS},
        headers=host.h,
    )
    assert r.status_code == 200, r.text
    host.gid, host.code = r.json()["gameId"], r.json()["code"]
    student = Player(app, host.code, "Eleve")
    assert host.view()["aiModeLabel"] == "IA en direct"

    rows: list[dict] = []
    answered: set[str] = set()
    t_start = time.time()
    host.act("start")
    while time.time() - t_start < 900:
        v = host.view()
        st, q = v["state"], (v.get("question") or {}).get("key")
        if st == "QUESTION_INTRO":
            if v["host"].get("next") == "open":
                host.act("open")
            else:
                time.sleep(0.2)  # countdown running; the server opens the question itself
        elif st == "QUESTION_OPEN":
            if q not in answered:  # one human answer, so the class average exists
                opts = student.state()["question"]["options"]
                conf = 50 if q in ("q3a", "q3b") else None
                assert student.answer(q, opts[0]["letter"], confidence=conf).status_code == 200
                answered.add(q)
            time.sleep(0.5)  # the server timer closes the window; the host never locks early
        elif st == "QUESTION_CLOSED":
            if q in ("q3a", "q3b"):
                host.wait_ai(q, timeout=60)
                for a in host.view()["ais"]:
                    rows.append({"question": q, **{k: a.get(k) for k in a}})
                host.act("advance")
            else:
                time.sleep(0.3)
        elif st == "RESULTS":
            res = v["results"]
            for a in res["ais"]:
                rows.append({"question": q, "correctAnswer": res["correct"], **a})
            host.act("advance")
        elif st in ("LEADERBOARD", "PODIUM"):
            host.act("advance")
        elif st == "ENDED":
            break
        else:
            time.sleep(0.3)
    final = host.view()
    assert final["state"] == "ENDED", final["state"]
    budget = final["host"]["budget"]

    # Per-job records straight from the database: q3a/q3b outcomes stay hidden on screen until the
    # q3c reveal, and the database also has latency and token usage for every system.

    db = sqlite3.connect(app.settings.database_url.split("///", 1)[1])
    keys = dict(db.execute("select id, key from questions"))
    jobs = [
        {
            "question": keys.get(qid),
            "system": system,
            "status": status,
            "choice": choice,
            "confidence": conf,
            "latency_ms": lat,
            "model_calls": mc,
            "tool_calls": tc,
            "usage": json.loads(usage or "{}"),
            "error": err,
            "settings": json.loads(settings or "{}"),
        }
        for qid, system, status, choice, conf, lat, mc, tc, usage, err, settings in db.execute(
            "select question_id, system, status, choice, confidence, latency_ms, model_calls, tool_calls,"
            " usage_json, error, settings_json from ai_jobs order by started_at"
        )
    ]
    db.close()

    report = {
        "kind": "live classroom game with real providers (opt-in test)",
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "duration_s": round(time.time() - t_start),
        "pack": "rehearsal-v1",
        "windows_s": DEFAULT_WINDOWS,
        "config": {k: v for k, v in cfg.items() if "api_key" not in k},
        "budget": budget,
        "ai_jobs": jobs,
        "screen_rows": rows,
    }
    out_dir = REPO_DIR / "data" / "live-runs"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"live-game-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nreport: {path}")
    for j in jobs:
        print(
            f"{j['question']:4} {j['system']:9} status={j['status']!s:10} choice={j['choice']!s:4} "
            f"latency={j['latency_ms']}ms calls={j['model_calls']} tools={j['tool_calls']} usage={j['usage']}"
        )
    print("budget:", budget)

    statuses = {row.get("status") for row in rows}
    assert rows, "no AI outcomes recorded"
    assert all(row.get("sourceLabel") in (None, "IA en direct") for row in rows)
    # Integration faults (bad request shape, auth) would show as provider errors on every call.
    assert statuses != {"provider_error"}, rows
