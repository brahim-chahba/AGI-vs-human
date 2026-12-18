"""HTTP API. Every response body is built from an explicit allowlist (views)."""

from __future__ import annotations

import asyncio
from typing import Any

import segno
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..engine.packs import PackError, build_rehearsal_pack, generate_live_pack
from ..research.export import export_session
from ..research.live import live_metrics
from ..sessions.rules import State
from ..sessions.service import GameError, GameService, server_now
from .security import (
    PLAYER_COOKIE,
    RateLimiter,
    Signer,
    check_origin,
    client_ip,
    require_host,
    verify_password,
)

router = APIRouter(prefix="/api")


def svc(request: Request) -> GameService:
    return request.app.state.service


def _err(e: GameError) -> JSONResponse:
    return JSONResponse({"code": e.code, "message": e.message, **e.extra}, status_code=e.status)


# ---------------------------------------------------------------- schemas
class LoginIn(BaseModel):
    password: str = Field(max_length=200)


class JoinIn(BaseModel):
    name: str = Field(max_length=64)


class SubmissionIn(BaseModel):
    questionKey: str = Field(max_length=8)
    choice: str = Field(max_length=2)
    confidence: int | None = None
    requestId: str = Field(max_length=64)
    status: str | None = Field(default=None, max_length=32)


class CreateSessionIn(BaseModel):
    packId: str = Field(max_length=40)
    aiMode: str = Field(max_length=16)
    windows: dict[str, int] | None = None
    replace: bool = False


class ActionIn(BaseModel):
    action: str = Field(max_length=32)
    expectedRevision: int | None = None
    requestId: str = Field(max_length=64)
    params: dict[str, Any] | None = None


class PreviewIn(BaseModel):
    packId: str = Field(max_length=40)


# ---------------------------------------------------------------- health
@router.get("/health", response_model=None)
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready", response_model=None)
async def ready(request: Request) -> JSONResponse:
    s = svc(request)
    db_ok = await s.db.ping()
    problem = s.s.public_url_problem()
    body = {
        "status": "ready" if db_ok else "degraded",
        "database": db_ok,
        "publicUrlOk": problem is None,
        "aiMode": s.s.ai_mode,
    }
    return JSONResponse(body, status_code=200 if db_ok else 503)


@router.get("/time", response_model=None)
async def server_time() -> dict[str, float]:
    return {"serverTime": server_now()}


# ---------------------------------------------------------------- auth
@router.post("/auth/login", response_model=None)
async def login(body: LoginIn, request: Request, response: Response) -> dict[str, Any]:
    check_origin(request)
    s = svc(request)
    limiter: RateLimiter = request.app.state.limiter
    limiter.check(f"login:{client_ip(request, s.s)}", 10, 60)
    if not verify_password(s.s.host_password_hash, body.password):
        raise HTTPException(401, {"code": "bad_password", "message": "Mot de passe incorrect."})
    signer: Signer = request.app.state.signer
    csrf = signer.issue_host(response)
    return {"ok": True, "csrf": csrf}


@router.post("/auth/logout", response_model=None)
async def logout(request: Request, response: Response, _h: dict = Depends(require_host)) -> dict[str, bool]:
    request.app.state.signer.clear_host(response)
    return {"ok": True}


@router.get("/auth/me", response_model=None)
async def me(request: Request) -> dict[str, Any]:
    signer: Signer = request.app.state.signer
    data = signer.read_host(request.cookies.get("bt_host"))
    return {"host": data is not None}


# ---------------------------------------------------------------- public room endpoints
@router.get("/active", response_model=None)
async def active(request: Request) -> JSONResponse:
    rt = await svc(request).active()
    if rt is None:
        return JSONResponse(
            {"code": "no_game", "message": "La partie n'a pas encore commencé."}, status_code=404
        )
    return JSONResponse({"code": rt.code, "state": rt.state, "joinable": rt.state != State.ENDED})


@router.get("/rooms/{code}/qr.svg", response_model=None)
async def qr(code: str, request: Request) -> Response:
    s = svc(request)
    try:
        s.runtime_by_code(code)
    except GameError as e:
        return _err(e)
    # Derived from the configured public origin, never from the request's Host header.
    import io

    buf = io.BytesIO()
    # A standalone SVG document (with namespace) so it renders inside <img>.
    segno.make(s.join_url(), error="m").save(
        buf,
        kind="svg",
        scale=10,
        border=2,
        dark="#06111F",
        light="#FFFFFF",
        xmldecl=False,
        svgclass=None,
        lineclass=None,
    )
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


@router.get("/rooms/{code}/qr.png", response_model=None)
async def qr_png(code: str, request: Request) -> Response:
    import io

    s = svc(request)
    try:
        s.runtime_by_code(code)
    except GameError as e:
        return _err(e)
    buf = io.BytesIO()
    segno.make(s.join_url(), error="m").save(buf, kind="png", scale=8, border=2)
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/rooms/{code}/join", response_model=None)
async def join(code: str, body: JoinIn, request: Request, response: Response) -> Any:
    check_origin(request)
    s = svc(request)
    limiter: RateLimiter = request.app.state.limiter
    # Generous: a whole class usually shares one school NAT address.
    limiter.check(f"join:{client_ip(request, s.s)}", 300, 60)
    try:
        rt = s.runtime_by_code(code)
        signer: Signer = request.app.state.signer
        existing = signer.read_player(request.cookies.get(PLAYER_COOKIE), rt.id)
        if existing and existing in rt.players and rt.players[existing].active:
            p = rt.players[existing]
        else:
            p = await s.join(rt, body.name)
            signer.issue_player(response, rt.id, p.id)
    except GameError as e:
        return _err(e)
    return {
        "player": {"id": p.id, "name": p.name},
        "code": rt.code,
        "notice": "Seuls votre pseudo et vos réponses sont enregistrés.",
    }


def _player_id(request: Request, s: GameService, code: str) -> tuple[Any, str | None]:
    rt = s.runtime_by_code(code)
    signer: Signer = request.app.state.signer
    pid = signer.read_player(request.cookies.get(PLAYER_COOKIE), rt.id)
    if pid is not None and pid not in rt.players:
        pid = None
    return rt, pid


@router.get("/rooms/{code}/state", response_model=None)
async def state(code: str, request: Request, role: str = "player") -> Any:
    s = svc(request)
    try:
        rt, pid = _player_id(request, s, code)
    except GameError as e:
        return _err(e)
    if role == "screen":
        return await s.locked(rt, lambda: s.screen_view(rt))
    if pid is None:
        return JSONResponse(
            {"code": "not_joined", "message": "Rejoignez la partie.", "state": rt.state}, status_code=401
        )
    mine = await s.my_answer(rt, pid)
    return await s.locked(rt, lambda: s.player_view(rt, pid, mine))


@router.post("/rooms/{code}/submissions", response_model=None)
async def submit(code: str, body: SubmissionIn, request: Request) -> Any:
    check_origin(request)
    s = svc(request)
    try:
        rt, pid = _player_id(request, s, code)
        if pid is None:
            raise GameError(401, "not_joined", "Rejoignez la partie avant de répondre.")
        limiter: RateLimiter = request.app.state.limiter
        limiter.check(f"answer:{pid}", 30, 60)
        receipt = await s.submit(rt, pid, body.questionKey, body.choice, body.confidence, body.requestId)
    except GameError as e:
        return _err(e)
    return {"ok": True, "message": "Réponse enregistrée", "receipt": receipt}


@router.get("/rooms/{code}/results", response_model=None)
async def public_results(code: str, request: Request) -> Any:
    """Published anonymous aggregates only (revealed questions)."""
    s = svc(request)
    try:
        rt = s.runtime_by_code(code)
    except GameError as e:
        return _err(e)
    published = []
    for key, res in rt.results.items():
        published.append(
            {
                "key": key,
                "roundLabel": res.get("roundLabel"),
                "correct": res["correct"],
                "counts": res["counts"],
                "responses": res["responses"],
                "eligible": res["eligible"],
                "classAnswer": res["classAnswer"],
                "ais": [
                    {
                        k: a.get(k)
                        for k in (
                            "system",
                            "label",
                            "status",
                            "choice",
                            "correct",
                            "elapsedMs",
                            "sourceLabel",
                        )
                    }
                    for a in res["ais"]
                ],
                "options": res["options"],
                "rule": res.get("rule"),
            }
        )
    board = None
    if rt.board and rt.state in (State.LEADERBOARD, State.PODIUM, State.ENDED):
        board = rt.board["summary"]
    return {
        "code": rt.code,
        "state": rt.state,
        "aiModeLabel": s.screen_view(rt)["aiModeLabel"],
        "published": published,
        "summary": board,
    }


# ---------------------------------------------------------------- host
@router.get("/host/readiness", response_model=None)
async def host_readiness(request: Request, _h: dict = Depends(require_host)) -> dict[str, Any]:
    s = svc(request)
    checks = await s.readiness()
    return {"checks": checks, "serverTime": server_now()}


@router.get("/host/packs", response_model=None)
async def packs(request: Request, _h: dict = Depends(require_host)) -> dict[str, Any]:
    return {
        "packs": [
            {"id": "rehearsal-v1", "title": "Pack de répétition (annexe A, vérifié)", "kind": "rehearsal"},
            {"id": "generated-<seed>", "title": "Pack généré à partir d'une graine", "kind": "generated"},
        ]
    }


@router.post("/host/packs/preview", response_model=None)
async def preview(body: PreviewIn, request: Request, _h: dict = Depends(require_host)) -> Any:
    try:
        if body.packId == "rehearsal-v1":
            pack = await asyncio.to_thread(build_rehearsal_pack)
        elif body.packId.startswith("generated-"):
            pack = await asyncio.to_thread(generate_live_pack, int(body.packId.split("-", 1)[1]))
        else:
            raise PackError("unknown pack")
    except (PackError, ValueError) as e:
        return JSONResponse({"code": "bad_pack", "message": f"Pack invalide : {e}"}, status_code=400)
    # Presenter-only preview (authenticated). The UI hides answers unless explicitly toggled.
    return {
        "id": pack["id"],
        "title": pack["title"],
        "hash": pack["hash"],
        "questions": [
            {
                "key": q["key"],
                "roundLabel": q["round_label"],
                "phaseLabel": q["phase_label"],
                "instruction": q["instruction"],
                "examples": q["examples"],
                "test": q["test"],
                "options": [
                    {"letter": o["letter"], "kind": o["kind"], "grid": o["grid"], "label": o["label"]}
                    for o in q["options"]
                ],
                "correct": q["correct"],
                "windowS": q["window_s"],
                "rule": q["reveal"]["rule"],
            }
            for q in pack["questions"]
        ],
    }


@router.post("/sessions", response_model=None)
async def create_session(body: CreateSessionIn, request: Request, _h: dict = Depends(require_host)) -> Any:
    s = svc(request)
    try:
        rt = await s.create_game(body.packId, body.aiMode, body.windows, body.replace)
    except GameError as e:
        return _err(e)
    return {
        "gameId": rt.id,
        "code": rt.code,
        "joinUrl": s.join_url(),
        "projectorUrl": f"{s.s.public_base_url.rstrip('/')}/show/{rt.code}",
    }


@router.get("/sessions", response_model=None)
async def list_sessions(request: Request, _h: dict = Depends(require_host)) -> dict[str, Any]:
    from sqlalchemy import select

    from ..storage.models import Game

    s = svc(request)
    async with s.db.session() as sess:
        games = (await sess.execute(select(Game).order_by(Game.created_at.desc()).limit(50))).scalars().all()
    return {
        "sessions": [
            {
                "id": g.id,
                "code": g.code,
                "state": g.state,
                "packId": g.pack_id,
                "aiMode": g.ai_mode,
                "createdAt": g.created_at.isoformat(),
                "expiresAt": g.expires_at.isoformat(),
            }
            for g in games
        ]
    }


async def _rt(request: Request, game_id: str) -> Any:
    try:
        return await svc(request).runtime_by_id(game_id)
    except GameError as e:
        raise HTTPException(e.status, {"code": e.code, "message": e.message}) from e


@router.get("/sessions/{game_id}", response_model=None)
async def get_session(game_id: str, request: Request, _h: dict = Depends(require_host)) -> Any:
    rt = await _rt(request, game_id)
    s = svc(request)
    return await s.locked(rt, lambda: s.host_view(rt))


@router.post("/sessions/{game_id}/actions", response_model=None)
async def action(game_id: str, body: ActionIn, request: Request, _h: dict = Depends(require_host)) -> Any:
    s = svc(request)
    rt = await _rt(request, game_id)
    if body.action == "reset" and not (body.params or {}).get("confirm"):
        return JSONResponse(
            {"code": "confirm", "message": "Confirmation requise pour réinitialiser."}, status_code=400
        )
    try:
        if body.action == "reset":
            await s.end_game(rt, reason="reset")
            new = await s.create_game(rt.pack["id"], rt.ai_mode, rt.settings.get("windows"), replace=True)
            return {"revision": new.revision, "gameId": new.id, "code": new.code}
        res = await s.host_action(rt, body.action, body.expectedRevision, body.requestId, body.params)
    except GameError as e:
        return _err(e)
    return {**res, "view": await s.locked(rt, lambda: s.host_view(rt))}


@router.get("/sessions/{game_id}/research", response_model=None)
async def research(game_id: str, request: Request, _h: dict = Depends(require_host)) -> Any:
    rt = await _rt(request, game_id)
    return await live_metrics(svc(request), rt)


@router.get("/sessions/{game_id}/exports/{fmt}", response_model=None)
async def export(game_id: str, fmt: str, request: Request, _h: dict = Depends(require_host)) -> Response:
    rt = await _rt(request, game_id)
    if fmt not in ("json", "answers.csv", "ai.csv", "summary.csv"):
        raise HTTPException(404, {"code": "format", "message": "Format inconnu."})
    content, media, filename = await export_session(svc(request), rt, fmt)
    return Response(
        content,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@router.delete("/sessions/{game_id}", response_model=None)
async def delete_session(game_id: str, request: Request, _h: dict = Depends(require_host)) -> Any:
    rt = await _rt(request, game_id)
    try:
        await svc(request).delete_game(rt)
    except GameError as e:
        return _err(e)
    return {"ok": True}


@router.post("/host/cleanup", response_model=None)
async def cleanup(request: Request, _h: dict = Depends(require_host)) -> dict[str, int]:
    return {"deleted": await svc(request).cleanup_expired()}


# ---------------------------------------------------------------- automated benchmark (read-only over HTTP)
@router.get("/benchmarks", response_model=None)
async def benchmarks(request: Request, _h: dict = Depends(require_host)) -> dict[str, Any]:
    from ..benchmark.results import list_runs

    return {"runs": await list_runs(svc(request).db)}


@router.get("/benchmarks/{run_id}", response_model=None)
async def benchmark_detail(run_id: str, request: Request, _h: dict = Depends(require_host)) -> Any:
    from ..benchmark.results import scored

    try:
        return await scored(svc(request).db, run_id)
    except KeyError:
        return JSONResponse({"code": "not_found", "message": "Run introuvable."}, status_code=404)


@router.get("/benchmarks/{run_id}/disagreements", response_model=None)
async def benchmark_disagreements(run_id: str, request: Request, _h: dict = Depends(require_host)) -> Any:
    from ..benchmark.results import disagreements

    try:
        return {"items": await disagreements(svc(request).db, run_id)}
    except KeyError:
        return JSONResponse({"code": "not_found", "message": "Run introuvable."}, status_code=404)


@router.get("/benchmarks/{run_id}/predictions/{task_id}/{query_key}", response_model=None)
async def benchmark_prediction(
    run_id: str, task_id: str, query_key: str, request: Request, _h: dict = Depends(require_host)
) -> Any:
    """Host-only research detail (includes the expected grid: the benchmark is not a live assessment)."""
    from ..benchmark.results import prediction_detail

    try:
        return await prediction_detail(svc(request).db, run_id, task_id, query_key)
    except KeyError:
        return JSONResponse({"code": "not_found", "message": "Introuvable."}, status_code=404)
