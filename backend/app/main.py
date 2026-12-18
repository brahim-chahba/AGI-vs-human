"""ASGI entry point: FastAPI (REST + static SPA) with Socket.IO mounted on the same origin.

Run with exactly one worker process: game state, timers and AI jobs live in this
process (see docs/DEPLOYMENT.md). `uvicorn app.main:app --workers 1`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import socketio
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from .api.realtime import SocketBroadcaster, create_sio, register
from .api.routes import router
from .api.security import RateLimiter, Signer
from .config import Settings, get_settings
from .sessions.service import GameService
from .storage.db import Database

log = logging.getLogger("bt")
MAX_BODY = 16_384


class BodyLimit(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        cl = request.headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > MAX_BODY:
            return JSONResponse(
                {"code": "too_large", "message": "Requête trop volumineuse."}, status_code=413
            )
        return await call_next(request)


class SecurityHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; connect-src 'self' ws: wss:; font-src 'self' data:",
        )
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp


def create_app(
    settings: Settings | None = None, db: Database | None = None, migrate: bool = True
) -> socketio.ASGIApp:
    s = settings or get_settings()
    if os.environ.get("WEB_CONCURRENCY", "1") not in ("", "1"):
        raise RuntimeError(
            "Beyond Training must run as a single process (WEB_CONCURRENCY=1): state and timers are in-process."
        )
    if not s.host_password_hash and not s.is_production:
        # Development convenience: a one-time presenter password, shown only in this server's console.
        import secrets as _secrets

        from .api.security import hash_password

        pw = _secrets.token_urlsafe(9)
        s = s.model_copy(update={"host_password_hash": hash_password(pw)})
        print(  # noqa: T201
            f"\n  HOST_PASSWORD_HASH est vide : mot de passe présentateur temporaire (dev) : {pw}\n"
            "  Pour un mot de passe stable : make host-password\n",
            flush=True,
        )
    database = db or Database(s.database_url)
    sio = create_sio(s.allowed_origins())
    service = GameService(database, s, SocketBroadcaster(sio))
    signer = Signer(s)
    limiter = RateLimiter()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if migrate:
            await database.migrate()
        else:
            await database.create_all()
        await service.startup()

        async def janitor() -> None:
            while True:
                await asyncio.sleep(600)
                try:
                    n = await service.cleanup_expired()
                    if n:
                        log.info("retention: deleted %d expired session(s)", n)
                except Exception:  # noqa: BLE001
                    log.exception("retention cleanup failed")

        task = asyncio.create_task(janitor())
        if not s.session_secret:
            log.warning("SESSION_SECRET is empty: using an ephemeral secret (cookies reset on restart).")
        yield
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await service.shutdown()
        await database.dispose()

    app = FastAPI(
        title="Beyond Training — Human vs AI",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.settings = s
    app.state.service = service
    app.state.signer = signer
    app.state.limiter = limiter
    app.add_middleware(BodyLimit)
    app.add_middleware(SecurityHeaders)
    app.include_router(router)

    @app.exception_handler(HTTPException)
    async def http_exc(_req: Request, exc: HTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
        return JSONResponse(detail, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_exc(_req: Request, _exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"code": "invalid", "message": "Requête invalide."}, status_code=422)

    register(sio, service, signer, limiter)

    static = Path(s.static_dir)

    @app.get("/{path:path}", include_in_schema=False, response_model=None)
    async def spa(path: str) -> FileResponse | JSONResponse:
        if path.startswith("api/"):
            return JSONResponse({"code": "not_found", "message": "Introuvable."}, status_code=404)
        target = (static / path).resolve()
        if path and target.is_file() and static.resolve() in target.parents:
            headers = (
                {"Cache-Control": "public, max-age=31536000, immutable"} if path.startswith("assets/") else {}
            )
            return FileResponse(target, headers=headers)
        index = static / "index.html"
        if index.exists():
            return FileResponse(index, headers={"Cache-Control": "no-store"})
        return JSONResponse(
            {"code": "no_frontend", "message": "Frontend non construit : lancez `make build`."},
            status_code=503,
        )

    asgi = socketio.ASGIApp(sio, other_asgi_app=app, socketio_path="/ws/socket.io")
    asgi.state = app.state  # type: ignore[attr-defined]
    asgi.fastapi = app  # type: ignore[attr-defined]
    return asgi


def __getattr__(name: str):  # lazy module attribute for `uvicorn app.main:app`
    if name == "app":
        return create_app()
    raise AttributeError(name)
