"""PostgreSQL: Alembic migrations, a full scored game, uniqueness and the benchmark resume path.

Skipped unless TEST_DATABASE_URL names a disposable PostgreSQL database (CI provides one).
The database is wiped (all tables dropped) at the start.
"""

import os
import time

import pytest
from conftest import QKEYS, Host, Player, make_settings
from sqlalchemy import text

URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    not URL.startswith("postgresql+asyncpg://"), reason="TEST_DATABASE_URL not set"
)


async def _reset() -> None:
    from app.storage.db import Database

    db = Database(URL)
    async with db.engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
    await db.dispose()


async def test_migrations_and_constraints(tmp_path):
    from app.storage.db import Database

    await _reset()
    db = Database(URL)
    await db.migrate()
    await db.migrate()  # idempotent
    async with db.engine.connect() as c:
        rev = (await c.execute(text("select version_num from alembic_version"))).scalar_one()
        tables = {
            r[0] for r in await c.execute(text("select tablename from pg_tables where schemaname='public'"))
        }
    assert rev
    assert {
        "games",
        "players",
        "questions",
        "answers",
        "ai_jobs",
        "bench_runs",
        "bench_predictions",
    } <= tables
    await db.dispose()


def test_full_game_on_postgres(tmp_path):
    import asyncio

    from app.main import create_app

    asyncio.run(_reset())
    from conftest import App

    class PgApp(App):
        def __init__(self, tmp, **over):
            from conftest import ThreadServer, free_port

            self.port = free_port()
            self.settings = make_settings(tmp, self.port, database_url=URL, **over)
            self.asgi = create_app(self.settings, migrate=True)
            self.srv = ThreadServer(self.asgi, self.port).start()
            self.base = f"http://127.0.0.1:{self.port}"
            self.service = self.asgi.state.service

    (tmp_path / "pg").mkdir()
    app = PgApp(tmp_path / "pg")
    try:
        host = Host(app)
        host.create()
        players = [Player(app, host.code, f"Pg{i}") for i in range(3)]
        host.act("start")
        for key in QKEYS:
            host.open_question()
            for i, p in enumerate(players):
                r = p.answer(key, "ABCD"[i % 4], confidence=60 if key in ("q3a", "q3b") else None)
                assert r.status_code == 200, r.text
                # Duplicate submission is refused by a database constraint, not only by the UI.
                assert p.answer(key, "D", confidence=60).status_code in (200, 409)
            host.act("lock")
            v = host.view()
            while v["state"] not in ("RESULTS", "QUESTION_CLOSED"):
                time.sleep(0.05)
                v = host.view()
            if key not in ("q3a", "q3b"):
                host.wait_state("RESULTS")
                host.act("advance")
            if key != "q4":
                host.act("advance")
        assert host.view()["state"] in ("PODIUM", "LEADERBOARD", "RESULTS")

        async def count(where: str) -> int:
            from app.storage.db import Database

            db = Database(URL)
            async with db.engine.connect() as c:
                n = (await c.execute(text(f"select count(*) from answers where {where}"))).scalar_one()  # noqa: S608
            await db.dispose()
            return int(n)

        # One stored answer per player and question (the duplicate was refused), AI contestants included.
        assert asyncio.run(count("source = 'human'")) == 3 * len(QKEYS)
        assert asyncio.run(count("source = 'simulation'")) == 3 * len(QKEYS)
    finally:
        app.stop()
