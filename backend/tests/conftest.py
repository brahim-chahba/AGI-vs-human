"""Test harness: real uvicorn servers in background threads (no mocks of the HTTP/WebSocket stack)."""

from __future__ import annotations

import socket
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

from app.api.security import hash_password
from app.config import Settings
from app.main import create_app

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
QKEYS = ["q1", "q2", "q3a", "q3b", "q3c", "q4"]
PASSWORD = "test-host-password"
_HASH = hash_password(PASSWORD)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ThreadServer:
    def __init__(self, app: Any, port: int):
        self.port = port
        self.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self) -> ThreadServer:
        self.thread.start()
        t0 = time.time()
        while not self.server.started:
            if time.time() - t0 > 30:
                raise RuntimeError("server did not start")
            time.sleep(0.05)
        return self

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(10)


def make_settings(tmp: Path, port: int, **over: Any) -> Settings:
    base: dict[str, Any] = dict(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite+aiosqlite:///{tmp / 'test.db'}",
        host_password_hash=_HASH,
        session_secret="s" * 40,
        public_base_url=f"http://127.0.0.1:{port}",
        ai_mode="simulation",
        countdown_seconds=0.15,
        results_delay_seconds=0.15,
        simulation_speed=0.0,
        static_dir=str(tmp / "nostatic"),
        replay_dir=str(tmp / "replays"),
        data_dir=str(tmp),
        model_timeout_seconds=8.0,
    )
    base.update(over)
    return Settings(**base)


class ProcessApp:
    """The app in its own uvicorn process, as deployed (used by the load test, so that the 50 simulated
    clients in the test process do not compete with the server for the same interpreter)."""

    def __init__(self, tmp: Path, **over: Any):
        import os
        import subprocess

        tmp.mkdir(parents=True, exist_ok=True)
        self.port = free_port()
        self.settings = make_settings(tmp, self.port, **over)
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "SYSTEMROOT")}
        for k, v in self.settings.model_dump().items():
            if v is not None:
                env[k.upper()] = str(v)
        self.log = open(tmp / "server.log", "w")  # noqa: SIM115
        self.proc = subprocess.Popen(  # noqa: S603
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--workers",
                "1",
                "--log-level",
                "warning",
            ],
            cwd=str(ROOT / "backend"),
            env=env,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        self.base = f"http://127.0.0.1:{self.port}"
        t0 = time.time()
        while True:
            try:
                if httpx.get(self.base + "/api/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if self.proc.poll() is not None or time.time() - t0 > 60:
                raise RuntimeError((tmp / "server.log").read_text())
            time.sleep(0.2)

    def client(self) -> httpx.Client:
        return httpx.Client(base_url=self.base, timeout=20)

    def host(self) -> Host:
        return Host(self)  # type: ignore[arg-type]

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except Exception:
            self.proc.kill()
        self.log.close()


class App:
    """A running app plus helpers for host / participant clients."""

    def __init__(self, tmp: Path, **over: Any):
        self.port = free_port()
        self.settings = make_settings(tmp, self.port, **over)
        self.asgi = create_app(self.settings, migrate=False)
        self.srv = ThreadServer(self.asgi, self.port).start()
        self.base = f"http://127.0.0.1:{self.port}"
        self.service = self.asgi.state.service

    def client(self) -> httpx.Client:
        return httpx.Client(base_url=self.base, timeout=20)

    def host(self) -> Host:
        return Host(self)

    def stop(self) -> None:
        self.srv.stop()


class Host:
    def __init__(self, app: App):
        self.app = app
        self.c = app.client()
        r = self.c.post("/api/auth/login", json={"password": PASSWORD})
        assert r.status_code == 200, r.text
        self.csrf = r.json()["csrf"]
        self.gid: str | None = None
        self.code: str | None = None

    @property
    def h(self) -> dict[str, str]:
        return {"x-csrf-token": self.csrf}

    def create(
        self, mode: str = "simulation", pack: str = "rehearsal-v1", window: int = 5, replace: bool = False
    ) -> dict[str, Any]:
        r = self.c.post(
            "/api/sessions",
            json={"packId": pack, "aiMode": mode, "windows": {k: window for k in QKEYS}, "replace": replace},
            headers=self.h,
        )
        assert r.status_code == 200, r.text
        d = r.json()
        self.gid, self.code = d["gameId"], d["code"]
        return d

    def view(self) -> dict[str, Any]:
        r = self.c.get(f"/api/sessions/{self.gid}")
        assert r.status_code == 200, r.text
        return r.json()

    def act(self, action: str, expect: int = 200, **params: Any) -> dict[str, Any]:
        r = self.c.post(
            f"/api/sessions/{self.gid}/actions",
            json={
                "action": action,
                "expectedRevision": self.view()["revision"],
                "requestId": uuid.uuid4().hex,
                "params": params,
            },
            headers=self.h,
        )
        assert r.status_code == expect, r.text
        return r.json()

    def wait_state(self, state: str, timeout: float = 15) -> dict[str, Any]:
        t0 = time.time()
        while time.time() - t0 < timeout:
            v = self.view()
            if v["state"] == state:
                return v
            time.sleep(0.05)
        raise AssertionError(f"state {state} not reached; now {self.view()['state']}")

    def open_question(self) -> dict[str, Any]:
        self.act("open")
        return self.wait_state("QUESTION_OPEN")

    def wait_ai(self, key: str, timeout: float = 20) -> None:
        t0 = time.time()
        while time.time() - t0 < timeout:
            st = self.view()["host"]["aiJobs"]
            if st and all(j["status"] not in ("running", "—") for j in st):
                return
            time.sleep(0.1)
        raise AssertionError(f"AI jobs still running: {self.view()['host']['aiJobs']}")


class Player:
    def __init__(self, app: App, code: str, name: str):
        self.c = app.client()
        self.code = code
        r = self.c.post(f"/api/rooms/{code}/join", json={"name": name})
        assert r.status_code == 200, r.text
        self.id = r.json()["player"]["id"]

    def state(self) -> dict[str, Any]:
        return self.c.get(f"/api/rooms/{self.code}/state").json()

    def answer(
        self, key: str, choice: str, confidence: int | None = None, request_id: str | None = None
    ) -> httpx.Response:
        return self.c.post(
            f"/api/rooms/{self.code}/submissions",
            json={
                "questionKey": key,
                "choice": choice,
                "confidence": confidence,
                "requestId": request_id or uuid.uuid4().hex,
            },
        )


@pytest.fixture
def app_factory(tmp_path):
    apps: list[Any] = []

    def make(process: bool = False, **over: Any) -> App:
        a = (ProcessApp if process else App)(tmp_path / f"a{len(apps)}", **over)
        (tmp_path / f"a{len(apps)}").mkdir(exist_ok=True)
        apps.append(a)
        return a

    yield make
    for a in apps:
        a.stop()


@pytest.fixture
def fake_provider(tmp_path):
    from tools.fake_provider.server import app as fake_app

    port = free_port()
    srv = ThreadServer(fake_app, port).start()
    yield f"http://127.0.0.1:{port}/v1"
    srv.stop()
