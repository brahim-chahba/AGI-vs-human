"""Live AI mode through the whole stack (controlled provider) and a 50-participant load test."""

import asyncio
import statistics
import time
import uuid

import httpx
import socketio
from conftest import QKEYS, Host, Player


def live_app(app_factory, fake_provider, std="fake-solver", rsn="fake-solver", **over):
    return app_factory(
        ai_mode="live",
        standard_base_url=fake_provider,
        standard_model=std,
        reasoning_base_url=fake_provider,
        reasoning_model=rsn,
        **over,
    )


def test_live_mode_game_with_provider(app_factory, fake_provider):
    app = live_app(app_factory, fake_provider)
    host = Host(app)
    ready = host.c.get("/api/host/readiness").json()["checks"]
    assert (
        ready["standard"]["ok"] is True and ready["agent"]["model"] == "fake-solver"
    )  # GET /models probe, free
    host.create(mode="live")
    v = host.view()
    assert v["aiModeLabel"] == "IA en direct" and all(a["sourceLabel"] == "IA en direct" for a in v["ais"])
    host.act("start")
    host.open_question()
    host.wait_ai("q1")
    host.act("lock")
    res = host.wait_state("RESULTS")["results"]
    by = {a["system"]: a for a in res["ais"]}
    assert by["standard"]["choice"] == res["correct"] and by["standard"]["status"] == "answer"
    assert by["agent"]["toolCalls"] == 1
    calls = host.view()["host"]["budget"]
    assert calls["requests_used"] >= 4  # standard 1 + reasoning 1 + agent 2


def test_provider_failure_does_not_block_the_class(app_factory, fake_provider):
    app = live_app(app_factory, fake_provider, std="fake-500", rsn="fake-429")
    host = Host(app)
    host.create(mode="live")
    p = Player(app, host.code, "Ana")
    host.act("start")
    host.open_question()
    p.answer("q1", "D")
    host.wait_ai("q1")
    host.act("lock")
    res = host.wait_state("RESULTS")["results"]
    assert {a["status"] for a in res["ais"]} == {"provider_error"}
    assert all(a["choice"] is None for a in res["ais"])
    assert res["responses"] == 1


def test_live_mode_refused_without_configuration(app_factory):
    app = app_factory(ai_mode="live")
    host = Host(app)
    r = host.c.post("/api/sessions", json={"packId": "rehearsal-v1", "aiMode": "live"}, headers=host.h)
    assert r.status_code == 400 and "MODEL" in r.json()["message"]


def test_replay_mode_without_recording_is_unavailable_not_simulated(app_factory):
    app = app_factory(ai_mode="replay", standard_model="m", reasoning_model="m")
    host = Host(app)
    host.create(mode="replay")
    host.act("start")
    host.open_question()
    host.wait_ai("q1")
    jobs = {j["status"] for j in host.view()["host"]["aiJobs"]}
    assert jobs == {"unavailable"}


# ---------------------------------------------------------------- load
by_key: dict = {}  # per-question acknowledgement latencies, for diagnosis


async def _bot(base: str, code: str, i: int, latencies: list, errors: list) -> None:
    async with httpx.AsyncClient(base_url=base, timeout=20) as c:
        r = await c.post(f"/api/rooms/{code}/join", json={"name": f"Bot {i:02d}"})
        if r.status_code != 200:
            errors.append(("join", r.status_code))
            return
        cookie = "; ".join(f"{k}={v}" for k, v in c.cookies.items())
        sio = socketio.AsyncClient(reconnection=True)
        current: dict = {}
        answered: set = set()

        @sio.on("snapshot")
        async def snap(d):
            current["view"] = d["view"]

        await sio.connect(
            base,
            socketio_path="/ws/socket.io",
            auth={"role": "player", "code": code},
            headers={"Cookie": cookie},
            transports=["websocket"],
        )
        try:
            t_end = time.time() + 120
            while time.time() < t_end:
                v = current.get("view") or {}
                q = v.get("question") or {}
                if v.get("state") == "ENDED":
                    break
                if (
                    v.get("state") == "QUESTION_OPEN"
                    and q.get("key") not in answered
                    and v.get("eligible", True)
                ):
                    key = q["key"]
                    answered.add(key)
                    await asyncio.sleep((i % 10) * 0.05)
                    letter = q["options"][i % len(q["options"])]["letter"]
                    t0 = time.perf_counter()
                    ack = await sio.call(
                        "answer",
                        {
                            "questionKey": key,
                            "choice": letter,
                            "confidence": 60 if q.get("confidence") else None,
                            "requestId": uuid.uuid4().hex,
                        },
                        timeout=10,
                    )
                    latencies.append(time.perf_counter() - t0)
                    by_key.setdefault(key, []).append(latencies[-1])
                    if not ack.get("ok"):
                        errors.append((key, ack.get("code")))
                await asyncio.sleep(0.05)
        finally:
            await sio.disconnect()


async def test_fifty_participants(app_factory):
    # Server in its own process (as deployed); 50 socket clients in this process.
    app = app_factory(process=True)
    host = await asyncio.to_thread(Host, app)
    await asyncio.to_thread(host.create, "simulation", "rehearsal-v1", 5)
    latencies: list = []
    by_key.clear()
    errors: list = []
    bots = [asyncio.create_task(_bot(app.base, host.code, i, latencies, errors)) for i in range(50)]
    t0 = time.time()
    while (await asyncio.to_thread(host.view))["players"]["count"] < 50:
        assert time.time() - t0 < 30, "bots did not join"
        await asyncio.sleep(0.2)
    await asyncio.to_thread(host.act, "start")
    for key in QKEYS:
        await asyncio.to_thread(host.open_question)
        t1 = time.time()
        while (await asyncio.to_thread(host.view))["state"] == "QUESTION_OPEN":
            assert time.time() - t1 < 15
            await asyncio.sleep(0.2)
        await asyncio.to_thread(host.wait_ai, key)
        v = await asyncio.to_thread(host.view)
        if v["state"] == "QUESTION_CLOSED" and key in ("q3a", "q3b"):
            await asyncio.to_thread(host.act, "advance")
        else:
            rv = await asyncio.to_thread(host.wait_state, "RESULTS")
            assert rv["results"]["responses"] == 50
            await asyncio.to_thread(host.act, "advance")
            if key != "q4":
                await asyncio.to_thread(host.act, "advance")
    await asyncio.gather(*bots, return_exceptions=True)
    assert errors == [], errors[:5]
    assert len(latencies) == 50 * len(QKEYS)
    p95 = statistics.quantiles(latencies, n=20)[18]
    for k, xs in by_key.items():
        print(f"\n  {k}: median {statistics.median(xs) * 1000:.0f} ms, max {max(xs) * 1000:.0f} ms")
    print(f"\nload: median ack {statistics.median(latencies) * 1000:.0f} ms, p95 {p95 * 1000:.0f} ms")
    assert p95 < 1.0, p95  # acknowledgement p95 under 1 s on this machine
    # AI work does not scale with the class size: exactly one job per system per phase.
    import sqlite3

    db = sqlite3.connect(app.settings.database_url.split("///", 1)[1])
    assert db.execute("select count(*) from ai_jobs").fetchone()[0] == 3 * len(QKEYS)
    assert db.execute("select count(*) from answers where source = 'human'").fetchone()[0] == 50 * len(QKEYS)
    print(
        f"\nload: {len(latencies)} answers, median ack {statistics.median(latencies) * 1000:.0f} ms, p95 {p95 * 1000:.0f} ms"
    )


def test_record_then_replay_game(app_factory, fake_provider):
    """`record-replay` freezes genuine responses; a replay game then serves them only for identical requests."""
    import asyncio as _asyncio

    from app.ai.record import record_pack

    app = app_factory(
        ai_mode="replay",
        standard_base_url=fake_provider,
        standard_model="fake-solver",
        reasoning_base_url=fake_provider,
        reasoning_model="fake-solver",
    )
    rec_settings = app.settings.model_copy(update={"ai_mode": "live"})
    summary = _asyncio.run(record_pack(rec_settings, "rehearsal-v1"))
    assert all(r["status"] in ("answer", "uncertain") for r in summary["results"]), summary["results"]
    assert len(summary["results"]) == 18

    host = Host(app)
    host.create(mode="replay")
    assert host.view()["aiModeLabel"] == "Exécution enregistrée"
    host.act("start")
    for key in QKEYS:
        host.open_question()
        host.wait_ai(key)
        jobs = {j["system"]: j["status"] for j in host.view()["host"]["aiJobs"]}
        assert set(jobs.values()) <= {"answer", "uncertain"}, (key, jobs)
        host.act("lock")
        v = host.view()
        while v["state"] not in ("RESULTS", "QUESTION_CLOSED"):
            time.sleep(0.05)
            v = host.view()
        if v["state"] == "RESULTS" or (v["state"] == "QUESTION_CLOSED" and key not in ("q3a", "q3b")):
            v = host.wait_state("RESULTS")
            assert all(a["sourceLabel"] == "Exécution enregistrée" for a in v["results"]["ais"])
            host.act("advance")
        if key != "q4":
            host.act("advance")
