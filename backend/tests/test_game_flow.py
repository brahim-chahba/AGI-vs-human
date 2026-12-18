"""Full classroom flow over real HTTP: host, projector view and several participants."""

import json
import time
import uuid

from conftest import QKEYS, Host, Player

EXTRA_EXAMPLE_INPUT = [[0, 0, 0, 2, 2], [0, 0, 0, 0, 0], [1, 1, 0, 0, 0], [1, 1, 0, 0, 0], [1, 1, 0, 0, 0]]
FRESH_TEST = [[0, 0, 0, 3, 3], [0, 0, 0, 3, 0], [4, 4, 0, 0, 0], [4, 4, 4, 0, 0], [4, 4, 4, 0, 0]]
PRIVATE_KEYS = (
    '"correct"',
    '"program"',
    '"rule"',
    '"steps"',
    '"reveal"',
    '"instruction_en"',
    '"task_id"',
    '"choice"',
)


def compact(obj) -> str:
    return json.dumps(obj, separators=(",", ":"))


def assert_no_private(obj, *, allow_results=False):
    s = json.dumps(obj)
    if not allow_results:
        for k in PRIVATE_KEYS:
            assert k not in s, f"leaked {k}: {s[:400]}"
        q = obj.get("question") or {}
        for o in q.get("options", []):
            assert set(o) <= {"letter", "kind", "grid"}, o


def correct_of(app, code, key):
    return app.service.runtime_by_code(code).qdefs[key]["correct"]


def wrong_of(app, code, key):
    qd = app.service.runtime_by_code(code).qdefs[key]
    return next(o["letter"] for o in qd["options"] if o["letter"] != qd["correct"] and o["kind"] == "grid")


def test_full_game(app_factory):
    app = app_factory()
    host = Host(app)
    host.create()
    code = host.code
    screen = app.client()
    sara, yanis = Player(app, code, "Sara"), Player(app, code, "Yanis")

    # Lobby: projector shows join URL from the configured origin and the AI contestants.
    v = screen.get(f"/api/rooms/{code}/state", params={"role": "screen"}).json()
    assert v["state"] == "LOBBY" and v["players"]["count"] == 2
    assert v["joinUrl"] == app.settings.public_base_url + "/"
    assert [a["label"] for a in v["ais"]] == ["Standard LLM", "Reasoning LLM", "Augmented Agent"]
    assert v["aiModeLabel"] == "Simulation"

    host.act("start")
    intro = screen.get(f"/api/rooms/{code}/state", params={"role": "screen"}).json()
    assert intro["state"] == "QUESTION_INTRO" and "examples" not in intro["question"]  # instruction only

    host.open_question()
    late = Player(app, code, "Late")  # joins during the open window

    pv = sara.state()
    assert pv["question"]["key"] == "q1" and len(pv["question"]["options"]) == 4
    assert_no_private(pv)
    assert_no_private(screen.get(f"/api/rooms/{code}/state", params={"role": "screen"}).json())
    assert_no_private(host.view())  # the host screen is projected

    good = correct_of(app, code, "q1")
    rid = uuid.uuid4().hex
    r1 = sara.answer("q1", good, request_id=rid)
    assert r1.status_code == 200 and r1.json()["message"] == "Réponse enregistrée"
    assert "correct" not in r1.json()["receipt"]
    # Idempotent retry returns the very same receipt; a second answer is refused.
    r2 = sara.answer("q1", good, request_id=rid)
    assert r2.json()["receipt"] == r1.json()["receipt"]
    r3 = sara.answer("q1", wrong_of(app, code, "q1"))
    assert r3.status_code == 409 and r3.json()["code"] == "already_answered"
    assert yanis.answer("q1", "E").status_code == 400
    assert late.answer("q1", good).status_code == 403  # late joiner observes, plays next round
    assert yanis.answer("q2", good).status_code == 409  # wrong phase rejected visibly
    assert yanis.answer("q1", wrong_of(app, code, "q1")).status_code == 200

    host.wait_ai("q1")
    host.act("lock")
    res = host.wait_state("RESULTS")["results"]
    assert res["correct"] == good and res["responses"] == 2 and res["eligible"] == 2
    assert sum(res["counts"].values()) == 2
    assert {a["system"] for a in res["ais"]} == {"standard", "reasoning", "agent"}
    assert all(a["sourceLabel"] == "Simulation" for a in res["ais"])
    assert res["steps"][0]["label"] == "Grille de test"
    mine = sara.state()["myResult"]
    assert mine["correct"] is True and 500 <= mine["points"] <= 1000
    assert yanis.state()["myResult"]["points"] == 0

    lb = host.act("advance")["view"]
    assert lb["state"] == "LEADERBOARD"
    names = [r["name"] for r in lb["leaderboard"]["rows"]]
    assert "Sara" in names and "Augmented Agent" in names

    # q2: nobody answers; early lock marks the phase shortened.
    host.act("advance")
    host.open_question()
    host.act("lock")
    assert host.view()["question"]["shortened"] is True
    host.wait_state("RESULTS")
    host.act("advance")
    host.act("advance")

    # q3a: initial phase, confidence required, no reveal; the future clue must not leak.
    assert host.view()["question"]["key"] == "q3a"
    host.open_question()
    for who in (
        screen.get(f"/api/rooms/{code}/state", params={"role": "screen"}).json(),
        sara.state(),
        host.view(),
    ):
        s = compact(who)
        assert compact(EXTRA_EXAMPLE_INPUT) not in s and compact(FRESH_TEST) not in s
        assert len(who["question"]["examples"]) == 2
    assert sara.answer("q3a", "A").status_code == 400  # confidence missing
    assert sara.answer("q3a", "A", confidence=150).status_code == 400
    insuff = next(
        o["letter"] for o in sara.state()["question"]["options"] if o["kind"] == "insufficient_information"
    )
    blue = next(
        o["letter"]
        for o in app.service.runtime_by_code(code).qdefs["q3a"]["options"]
        if o["program"] == ["keep_1"]
    )
    assert sara.answer("q3a", insuff, confidence=75).status_code == 200
    assert yanis.answer("q3a", blue, confidence=100).status_code == 200
    assert (
        late.answer("q3a", blue, confidence=50).status_code == 200
    )  # joined before q3a opened: in the cohort
    host.wait_ai("q3a")
    host.act("lock")
    v = host.wait_state("QUESTION_CLOSED")
    time.sleep(0.4)
    assert host.view()["state"] == "QUESTION_CLOSED" and "results" not in host.view()  # no reveal after q3a
    assert app.client().get(f"/api/rooms/{code}/results").json()["published"][0]["key"] == "q1"

    # q3b: the new example appears; same query.
    assert host.act("advance")["view"]["question"]["key"] == "q3b"
    host.open_question()
    q = sara.state()["question"]
    assert len(q["examples"]) == 3 and q["examples"][2]["new"] is True
    assert compact(FRESH_TEST) not in compact(sara.state())
    orange = correct_of(app, code, "q3b")
    sara.answer("q3b", orange, confidence=80)
    yanis.answer("q3b", blue, confidence=60)
    host.wait_ai("q3b")
    host.act("lock")
    host.wait_state("QUESTION_CLOSED")
    host.act("advance")

    # q3c: fresh transfer, then all three stages revealed.
    host.open_question()
    sara.answer("q3c", correct_of(app, code, "q3c"))
    host.wait_ai("q3c")
    host.act("lock")
    res = host.wait_state("RESULTS")["results"]
    assert [s["key"] for s in res["stages"]] == ["q3a", "q3b", "q3c"]
    rev = res["revision"]
    assert (
        rev["paired"] == 2
        and rev["changed"] == 1
        and rev["initialInsufficient"] == 1
        and rev["targetAfter"] == 1
    )
    assert res["stages"][0]["correct"] is None  # the initial vote is never graded

    host.act("advance")
    host.act("advance")
    host.open_question()
    host.wait_ai("q4")
    host.act("lock")
    res = host.wait_state("RESULTS")["results"]
    agent = next(a for a in res["ais"] if a["system"] == "agent")
    assert agent["toolCalls"] >= 1 and any("program" in t for t in agent["trace"])
    assert res["discussion"].startswith("Sur quelles grilles")
    host.act("advance")
    pod = host.act("advance")["view"]
    assert pod["state"] == "PODIUM" and pod["podium"]["step"] == 0
    for step in range(1, 5):
        assert host.act("advance")["view"]["podium"]["step"] == step
    assert host.act("advance")["view"]["state"] == "ENDED"

    # Ended: joins and submissions disabled; review and export still work.
    assert Player.__new__(Player) is not None
    r = app.client().post(f"/api/rooms/{code}/join", json={"name": "After"})
    assert r.status_code == 410
    m = host.c.get(f"/api/sessions/{host.gid}/research").json()
    assert m["round3"]["uncertaintyRecognition"] == {"n": 1, "of": 3}
    assert m["round3"]["transferSuccess"] == {"n": 1, "of": 1}
    assert m["scientificUse"] is False  # simulations never count as measured data
    exp = host.c.get(f"/api/sessions/{host.gid}/exports/json").json()
    blob = json.dumps(exp)
    assert "Sara" not in blob and "Yanis" not in blob  # pseudonyms only
    assert exp["expected_outputs_included"] is True
    csv = host.c.get(f"/api/sessions/{host.gid}/exports/answers.csv").text
    assert csv.startswith("\ufeffgame,question")


def test_skip_question_and_system(app_factory):
    app = app_factory()
    host = Host(app)
    host.create()
    host.act("start")
    host.act("skip_system", system="agent")
    host.open_question()
    host.wait_ai("q1")
    jobs = {j["system"]: j["status"] for j in host.view()["host"]["aiJobs"]}
    assert jobs["agent"] == "unavailable"
    host.act("skip_question")
    v = host.view()
    assert v["state"] == "QUESTION_INTRO" and v["question"]["key"] == "q2"
    assert app.service.runtime_by_code(host.code).questions["q1"].status == "skipped"


def test_timer_closes_without_presenter(app_factory):
    app = app_factory()
    host = Host(app)
    host.create(window=5)
    p = Player(app, host.code, "Ines")
    host.act("start")
    v = host.open_question()
    q = v["question"]
    assert abs((q["deadline"] - q["openedAt"]) - 5) < 0.01
    host.wait_state("RESULTS", timeout=12)  # server closes on expiry and reveals
    r = p.answer("q1", "A")
    assert r.status_code == 409


def test_reset_requires_confirmation_and_single_active_game(app_factory):
    app = app_factory()
    host = Host(app)
    host.create()
    r = host.c.post("/api/sessions", json={"packId": "rehearsal-v1", "aiMode": "simulation"}, headers=host.h)
    assert r.status_code == 409 and r.json()["code"] == "active_game"
    r = host.c.post(
        f"/api/sessions/{host.gid}/actions",
        json={"action": "reset", "requestId": uuid.uuid4().hex, "params": {}},
        headers=host.h,
    )
    assert r.status_code == 400
    r = host.c.post(
        f"/api/sessions/{host.gid}/actions",
        json={"action": "reset", "requestId": uuid.uuid4().hex, "params": {"confirm": True}},
        headers=host.h,
    )
    assert r.status_code == 200 and r.json()["code"] != host.code


def test_generated_pack_session(app_factory):
    app = app_factory()
    host = Host(app)
    host.create(pack="generated-5")
    assert host.view()["packTitle"].startswith("Pack généré")
    pre = host.c.post("/api/host/packs/preview", json={"packId": "generated-5"}, headers=host.h).json()
    assert len(pre["questions"]) == len(QKEYS)
