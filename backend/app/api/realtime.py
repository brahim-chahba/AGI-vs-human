"""Socket.IO gateway (WebSocket with automatic long-polling fallback).

Rooms: screens:<game>, host:<game>, player:<player>. A connection only ever
joins rooms its credentials allow. Clients only send intents (clock sync,
answers); the server owns state.
"""

from __future__ import annotations

import logging
from typing import Any

import socketio

from ..sessions.service import GameError, GameService, server_now
from .security import HOST_COOKIE, PLAYER_COOKIE, RateLimiter, Signer, cookies_from_environ

log = logging.getLogger("bt.realtime")


class SocketBroadcaster:
    def __init__(self, sio: socketio.AsyncServer):
        self.sio = sio

    async def emit(self, event: str, data: dict[str, Any], room: str) -> None:
        await self.sio.emit(event, data, room=room)


def create_sio(origins: list[str]) -> socketio.AsyncServer:
    return socketio.AsyncServer(
        async_mode="asgi",
        cors_allowed_origins=origins,
        ping_interval=10,
        ping_timeout=20,
        max_http_buffer_size=16_384,
    )


def register(sio: socketio.AsyncServer, service: GameService, signer: Signer, limiter: RateLimiter) -> None:
    @sio.event
    async def connect(sid: str, environ: dict[str, Any], auth: dict[str, Any] | None) -> bool:
        auth = auth or {}
        role = auth.get("role")
        code = str(auth.get("code") or "")
        cookies = cookies_from_environ(environ)
        try:
            rt = service.runtime_by_code(code)
        except GameError:
            return False
        if role == "host":
            if signer.read_host(cookies.get(HOST_COOKIE)) is None:
                return False
            await sio.enter_room(sid, f"host:{rt.id}")
            await sio.save_session(sid, {"role": "host", "game": rt.id})
            env = await service.locked(rt, lambda: service._envelope(rt, {"view": service.host_view(rt)}))
            await sio.emit("snapshot", env, to=sid)
        elif role == "screen":
            await sio.enter_room(sid, f"screens:{rt.id}")
            await sio.save_session(sid, {"role": "screen", "game": rt.id})
            env = await service.locked(rt, lambda: service._envelope(rt, {"view": service.screen_view(rt)}))
            await sio.emit("snapshot", env, to=sid)
        elif role == "player":
            pid = signer.read_player(cookies.get(PLAYER_COOKIE), rt.id)
            if pid is None or pid not in rt.players:
                return False
            await sio.enter_room(sid, f"player:{pid}")
            await sio.save_session(sid, {"role": "player", "game": rt.id, "player": pid})
            mine = await service.my_answer(rt, pid)
            env = await service.locked(
                rt, lambda: service._envelope(rt, {"view": service.player_view(rt, pid, mine)})
            )
            await sio.emit("snapshot", env, to=sid)
        else:
            return False
        return True

    @sio.event
    async def clock(sid: str, data: Any = None) -> dict[str, float]:
        """NTP-style ping: the client measures round trip and offset."""
        return {"serverTime": server_now()}

    @sio.event
    async def resync(sid: str, data: Any = None) -> dict[str, Any] | None:
        sess = await sio.get_session(sid)
        rt = service.games.get(sess.get("game", ""))
        if rt is None:
            return None
        if sess["role"] == "host":
            return await service.locked(rt, lambda: service._envelope(rt, {"view": service.host_view(rt)}))
        if sess["role"] == "screen":
            return await service.locked(rt, lambda: service._envelope(rt, {"view": service.screen_view(rt)}))
        pid = sess["player"]
        mine = await service.my_answer(rt, pid)
        return await service.locked(
            rt, lambda: service._envelope(rt, {"view": service.player_view(rt, pid, mine)})
        )

    @sio.event
    async def answer(sid: str, data: Any) -> dict[str, Any]:
        sess = await sio.get_session(sid)
        if sess.get("role") != "player" or not isinstance(data, dict):
            return {"ok": False, "code": "forbidden", "message": "Action non autorisée."}
        rt = service.games.get(sess["game"])
        if rt is None:
            return {"ok": False, "code": "not_found", "message": "Partie introuvable."}
        try:
            limiter.check(f"answer:{sess['player']}", 30, 60)
        except Exception:  # noqa: BLE001
            return {"ok": False, "code": "rate_limited", "message": "Trop de requêtes."}
        try:
            conf = data.get("confidence")
            receipt = await service.submit(
                rt,
                sess["player"],
                str(data.get("questionKey", ""))[:8],
                str(data.get("choice", ""))[:2],
                conf if isinstance(conf, int) and not isinstance(conf, bool) else None,
                str(data.get("requestId", ""))[:64],
            )
        except GameError as e:
            return {"ok": False, "code": e.code, "message": e.message, **e.extra}
        return {"ok": True, "message": "Réponse enregistrée", "receipt": receipt}
