"""Security boundaries, Socket.IO behaviour, restart recovery, QR decoding and exports."""

import asyncio
import io
import json
import time
import uuid

import pytest
import socketio
from conftest import PASSWORD, App, Host, Player

from app.research.export import safe_cell, to_csv


# ---------------------------------------------------------------- auth / CSRF / origin
def test_host_endpoints_require_login(app_factory):
    app = app_factory()
    c = app.client()
    assert c.get("/api/host/readiness").status_code == 401
    assert c.post("/api/sessions", json={"packId": "rehearsal-v1", "aiMode": "simulation"}).status_code == 401
    assert c.post("/api/auth/login", json={"password": "wrong"}).status_code == 401


def test_csrf_and_origin(app_factory):
    app = app_factory()
    host = Host(app)
    body = {"packId": "rehearsal-v1", "aiMode": "simulation"}
    assert host.c.post("/api/sessions", json=body).status_code == 403  # no CSRF header
    assert host.c.post("/api/sessions", json=body, headers={"x-csrf-token": "forged"}).status_code == 403
    r = host.c.post("/api/sessions", json=body, headers={**host.h, "origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["code"] == "origin"
    r = host.c.post("/api/sessions", json=body, headers={**host.h, "origin": app.settings.public_base_url})
    assert r.status_code == 200


def test_cookie_attributes(app_factory):
    app = app_factory()
    r = app.client().post("/api/auth/login", json={"password": PASSWORD})
    cookies = r.headers.get_list("set-cookie")
    host_cookie = next(c for c in cookies if c.startswith("bt_host="))
    assert "HttpOnly" in host_cookie and "SameSite=strict" in host_cookie.replace("Strict", "strict")


def test_login_rate_limited(app_factory):
    app = app_factory()
    c = app.client()
    codes = [c.post("/api/auth/login", json={"password": "x"}).status_code for _ in range(12)]
    assert 429 in codes


def test_body_size_limit_and_validation(app_factory):
    app = app_factory()
    host = Host(app)
    host.create()
    c = app.client()
    r = c.post(
        f"/api/rooms/{host.code}/join",
        content=b"{" + b" " * 20000 + b"}",
        headers={"content-type": "application/json"},
    )
    assert r.status_code == 413
    r = c.post(f"/api/rooms/{host.code}/join", json={"name": 5})
    assert r.status_code == 422


def test_player_cookie_is_bound_to_game(app_factory):
    app = app_factory()
    host = Host(app)
    host.create()
    p = Player(app, host.code, "Nora")
    old_code = host.code
    host.create(replace=True)
    assert host.code != old_code
    # The cookie from the previous game does not identify a player in the new one.
    r = p.c.get(f"/api/rooms/{host.code}/state")
    assert r.status_code == 401
    # A forged cookie is ignored.
    c = app.client()
    c.cookies.set(f"bt_player_{host.gid}", "forged")
    assert c.get(f"/api/rooms/{host.code}/state").status_code == 401


def test_name_rules(app_factory):
    app = app_factory()
    host = Host(app)
    host.create()
    c = app.client()
    assert c.post(f"/api/rooms/{host.code}/join", json={"name": ""}).status_code == 400
    assert c.post(f"/api/rooms/{host.code}/join", json={"name": "x" * 30}).status_code == 400
    Player(app, host.code, "Sara")
    r = app.client().post(f"/api/rooms/{host.code}/join", json={"name": "sara"})
    assert r.status_code == 409 and r.json()["suggestion"].lower() == "sara 2"
    r = app.client().post(f"/api/rooms/{host.code}/join", json={"name": "Standard LLM"})
    assert r.status_code in (400, 409)  # AI names are reserved


def test_kick_and_rename(app_factory):
    app = app_factory()
    host = Host(app)
    host.create()
    p = Player(app, host.code, "Toto")
    host.act("rename", playerId=p.id, name="Tom")
    assert p.state()["me"]["name"] == "Tom"
    host.act("kick", playerId=p.id)
    host.act("start")
    host.open_question()
    assert p.answer("q1", "A").status_code in (403, 401)


def test_stale_and_duplicate_host_actions(app_factory):
    app = app_factory()
    host = Host(app)
    host.create()
    rev = host.view()["revision"]
    rid = uuid.uuid4().hex
    body = {"action": "start", "expectedRevision": rev, "requestId": rid, "params": {}}
    r1 = host.c.post(f"/api/sessions/{host.gid}/actions", json=body, headers=host.h)
    r2 = host.c.post(f"/api/sessions/{host.gid}/actions", json=body, headers=host.h)  # same request retried
    assert r1.status_code == 200 and r2.status_code == 200
    assert host.view()["question"]["key"] == "q1"  # applied exactly once
    stale = {"action": "advance", "expectedRevision": rev, "requestId": uuid.uuid4().hex, "params": {}}
    r3 = host.c.post(f"/api/sessions/{host.gid}/actions", json=stale, headers=host.h)
    assert r3.status_code == 409 and r3.json()["code"] == "stale"


def test_public_results_only_published_aggregates(app_factory):
    app = app_factory()
    host = Host(app)
    host.create()
    host.act("start")
    host.open_question()
    r = app.client().get(f"/api/rooms/{host.code}/results").json()
    assert r["published"] == []  # nothing before the reveal
    host.wait_ai("q1")
    host.act("lock")
    host.wait_state("RESULTS")
    r = app.client().get(f"/api/rooms/{host.code}/results").json()
    assert r["published"][0]["key"] == "q1" and "players" not in json.dumps(r)


def test_frontend_bundle_has_no_answer_key():
    """The static bundle (if built) must not contain fixture expectations or programs."""
    from pathlib import Path

    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if not dist.exists():
        pytest.skip("frontend not built")
    blob = "".join(
        p.read_text(errors="ignore")
        for p in dist.rglob("*")
        if p.is_file() and p.suffix in (".js", ".html", ".css", ".json")
    )
    for needle in ("keep_smallest", "swap_1_2", "rotate_cw", "live-01", '"expected"', "mirror_lr"):
        assert needle not in blob, needle


# ---------------------------------------------------------------- QR
def test_qr_encodes_configured_public_url(app_factory):
    import zxingcpp
    from PIL import Image

    app = app_factory()
    host = Host(app)
    host.create()
    app.settings.public_base_url = (
        "https://quiz.example.org"  # the join URL follows configuration, not the request
    )
    c = app.client()
    png = c.get(f"/api/rooms/{host.code}/qr.png", headers={"host": "attacker.example"})
    assert png.status_code == 200
    res = zxingcpp.read_barcodes(Image.open(io.BytesIO(png.content)))
    assert res and res[0].text == "https://quiz.example.org/"
    svg = c.get(f"/api/rooms/{host.code}/qr.svg")
    assert svg.headers["content-type"].startswith("image/svg+xml") and "<svg" in svg.text


# ---------------------------------------------------------------- restart
def test_restart_restores_state_and_cookies(tmp_path):
    d = tmp_path / "persist"
    d.mkdir()
    a = App(d)
    host = Host(a)
    host.create(window=30)
    p = Player(a, host.code, "Lina")
    host.act("start")
    host.open_question()
    assert p.answer("q1", "B").status_code == 200
    code, gid = host.code, host.gid
    cookies = dict(p.c.cookies)
    a.stop()

    b = App(d)
    try:
        h2 = Host(b)
        h2.gid, h2.code = gid, code
        v = h2.view()
        assert v["state"] == "QUESTION_OPEN" and v["question"]["key"] == "q1"
        c = b.client()
        for k, val in cookies.items():
            c.cookies.set(k, val)
        st = c.get(f"/api/rooms/{code}/state").json()
        assert st["myAnswer"]["choice"] == "B"
        # AI jobs in flight were marked interrupted, never silently re-sent.
        assert {j["status"] for j in v["host"]["aiJobs"]} <= {
            "interrupted",
            "answer",
            "uncertain",
            "late",
            "unavailable",
        }
        h2.act("lock")
        h2.wait_state("RESULTS")
    finally:
        b.stop()


# ---------------------------------------------------------------- Socket.IO
async def _sio_client(base: str, role: str, code: str, cookie: str = "") -> tuple[socketio.AsyncClient, list]:
    events: list = []
    client = socketio.AsyncClient(reconnection=False)

    @client.on("*")
    async def any_event(event, data):
        events.append((event, data))

    @client.on("snapshot")
    async def snap(data):
        events.append(("snapshot", data))

    await client.connect(
        base,
        socketio_path="/ws/socket.io",
        auth={"role": role, "code": code},
        headers={"Cookie": cookie} if cookie else {},
        transports=["websocket"],
    )
    return client, events


async def test_socket_roles_and_answers(app_factory):
    app = app_factory()
    host = await asyncio.to_thread(Host, app)
    await asyncio.to_thread(host.create)
    p = await asyncio.to_thread(Player, app, host.code, "Sami")
    pcookie = "; ".join(f"{k}={v}" for k, v in p.c.cookies.items())

    screen, sev = await _sio_client(app.base, "screen", host.code)
    player, pev = await _sio_client(app.base, "player", host.code, pcookie)
    # A player role without a valid cookie is refused; a host role without login too.
    with pytest.raises(socketio.exceptions.ConnectionError):
        await _sio_client(app.base, "player", host.code)
    with pytest.raises(socketio.exceptions.ConnectionError):
        await _sio_client(app.base, "host", host.code)

    clk = await player.call("clock", {})
    assert abs(clk["serverTime"] - time.time()) < 60

    await asyncio.to_thread(host.act, "start")
    await asyncio.to_thread(host.open_question)
    await asyncio.sleep(0.3)
    assert any(e == "snapshot" and d["view"]["state"] == "QUESTION_OPEN" for e, d in sev)
    for e, d in sev + pev:
        s = json.dumps(d)
        assert '"correct"' not in s and '"program"' not in s and '"rule"' not in s

    rid = uuid.uuid4().hex
    ack = await player.call("answer", {"questionKey": "q1", "choice": "C", "requestId": rid})
    assert ack["ok"] is True and ack["message"] == "Réponse enregistrée"
    again = await player.call("answer", {"questionKey": "q1", "choice": "C", "requestId": rid})
    assert again["receipt"] == ack["receipt"]
    bad = await player.call("answer", {"questionKey": "q1", "choice": "Z", "requestId": uuid.uuid4().hex})
    assert bad["ok"] is False
    # A screen connection cannot answer.
    assert (await screen.call("answer", {"questionKey": "q1", "choice": "A", "requestId": "x"}))[
        "ok"
    ] is False
    await asyncio.sleep(0.2)
    assert any(e == "submission_count" for e, _ in sev)  # live response counter on the projector

    # Reconnect: a fresh connection gets a full snapshot including the recorded answer.
    await player.disconnect()
    player2, pev2 = await _sio_client(app.base, "player", host.code, pcookie)
    await asyncio.sleep(0.3)
    snap = next(d for e, d in pev2 if e == "snapshot")
    assert snap["view"]["myAnswer"]["choice"] == "C"
    await player2.disconnect()
    await screen.disconnect()


# ---------------------------------------------------------------- exports
def test_formula_injection_mitigated():
    for v in ("=1+1", "+SUM(A1)", "-2", "@cmd", "\tx"):
        assert safe_cell(v).startswith("'")
    assert safe_cell("Sara") == "Sara" and safe_cell(3) == 3
    csv = to_csv([{"a": '=HYPERLINK("x")'}], ["a"])
    assert "'=HYPERLINK" in csv


def test_migration_matches_models(tmp_path):
    """Alembic head produces exactly the schema declared by the models."""
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine

    from app.storage.db import BACKEND_DIR
    from app.storage.models import Base

    url = f"sqlite+aiosqlite:///{tmp_path / 'm.db'}"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    eng = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    with eng.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == [], diff


def test_migration_0002_keeps_existing_answers(tmp_path):
    """Upgrading a populated 0001 database to head keeps players and answers (no cascade on rebuild)."""
    import sqlite3

    from alembic import command
    from alembic.config import Config

    from app.storage.db import BACKEND_DIR

    path = tmp_path / "up.db"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{path}")
    command.upgrade(cfg, "0001")
    c = sqlite3.connect(path)
    c.execute("PRAGMA foreign_keys=ON")
    cols = lambda t: [r[1] for r in c.execute(f"PRAGMA table_info({t})")]  # noqa: E731
    row = {
        "games": {
            "id": "g1",
            "code": "ABCDE",
            "pack_id": "p",
            "pack_hash": "h",
            "pack_json": "{}",
            "ai_mode": "simulation",
            "state": "LOBBY",
            "revision": 0,
            "created_at": 1.0,
            "settings_json": "{}",
        },
        "players": {
            "id": "g1:ai:standard",
            "game_id": "g1",
            "kind": "ai",
            "system": "standard",
            "name": "Standard LLM",
            "name_key": "~ai~standard",
            "joined_at": 1.0,
            "active": 1,
            "pseudonym": "AI1",
        },
        "questions": {
            "id": "q1id",
            "game_id": "g1",
            "key": "q1",
            "ordinal": 0,
            "status": "revealed",
            "window_s": 30,
        },
        "answers": {
            "game_id": "g1",
            "question_id": "q1id",
            "player_id": "g1:ai:standard",
            "request_id": "r1",
            "choice": "D",
            "status": "answer",
            "received_at": 2.0,
            "elapsed_ms": 900,
            "points": 0,
            "late": 0,
            "source": "simulation",
        },
    }
    for table, values in row.items():
        present = set(cols(table))
        v = {k: x for k, x in values.items() if k in present}
        for _cid, name, typ, notnull, default, pk in c.execute(f"PRAGMA table_info({table})"):
            if notnull and default is None and name not in v and not (pk and typ.upper() == "INTEGER"):
                v[name] = 0 if typ.upper() in ("INTEGER", "FLOAT", "BOOLEAN") else "x"
        c.execute(f"INSERT INTO {table} ({','.join(v)}) VALUES ({','.join('?' * len(v))})", list(v.values()))  # noqa: S608
    c.commit()
    c.close()
    command.upgrade(cfg, "head")
    c = sqlite3.connect(path)
    assert c.execute("select count(*) from answers where player_id='g1:ai:standard'").fetchone()[0] == 1
    assert c.execute("select count(*) from players").fetchone()[0] == 1
    c.close()


def test_unauthenticated_posts_reject_foreign_origin(app_factory):
    """Login, join and answers refuse a cross-site Origin (defence in depth on top of SameSite cookies)."""
    from conftest import PASSWORD

    app = app_factory()
    host = Host(app)
    host.create()
    evil = {"Origin": "https://evil.example"}
    with app.client() as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}, headers=evil).status_code == 403
        assert (
            c.post(f"/api/rooms/{host.code}/join", json={"name": "Mallory"}, headers=evil).status_code == 403
        )
        ok = c.post(f"/api/rooms/{host.code}/join", json={"name": "Alice"}, headers={"Origin": app.base})
        assert ok.status_code == 200, ok.text
        r = c.post(
            f"/api/rooms/{host.code}/submissions",
            json={"questionKey": "q1", "choice": "A", "requestId": "abcdefgh1234"},
            headers=evil,
        )
        assert r.status_code == 403
