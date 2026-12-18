"""Presenter authentication, signed participant cookies, CSRF and rate limits."""

from __future__ import annotations

import secrets
import time
from collections import defaultdict, deque
from http.cookies import SimpleCookie
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException, Request, Response
from itsdangerous import BadSignature, URLSafeTimedSerializer

from ..config import Settings

HOST_COOKIE = "bt_host"
CSRF_COOKIE = "bt_csrf"
PLAYER_COOKIE = "bt_player"
HOST_MAX_AGE = 12 * 3600

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    if not stored_hash or not password:
        return False
    try:
        return _hasher.verify(stored_hash, password)
    except (VerificationError, InvalidHashError):
        return False


CLOCK_SKEW_S = 300


def _loads(ser: URLSafeTimedSerializer, value: str, max_age: int) -> Any:
    """Verify signature and age ourselves: itsdangerous rejects any negative age, which breaks
    freshly issued cookies when the host clock is stepped backwards (NTP / VM time sync)."""
    data, signed_at = ser.loads(value, return_timestamp=True)
    age = time.time() - signed_at.timestamp()
    if age > max_age or age < -CLOCK_SKEW_S:
        raise BadSignature("expired")
    return data


class Signer:
    def __init__(self, settings: Settings):
        self.s = settings
        self.host = URLSafeTimedSerializer(settings.secret(), salt="bt-host-v1")
        self.player = URLSafeTimedSerializer(settings.secret(), salt="bt-player-v1")

    @property
    def secure(self) -> bool:
        return self.s.public_base_url.startswith("https://")

    # ---------------------------------------------------------------- host
    def issue_host(self, response: Response) -> str:
        csrf = secrets.token_urlsafe(24)
        token = self.host.dumps({"sub": "host", "csrf": csrf, "sid": secrets.token_urlsafe(8)})
        response.set_cookie(
            HOST_COOKIE,
            token,
            max_age=HOST_MAX_AGE,
            httponly=True,
            secure=self.secure,
            samesite="strict",
            path="/",
        )
        response.set_cookie(
            CSRF_COOKIE,
            csrf,
            max_age=HOST_MAX_AGE,
            httponly=False,
            secure=self.secure,
            samesite="strict",
            path="/",
        )
        return csrf

    def clear_host(self, response: Response) -> None:
        response.delete_cookie(HOST_COOKIE, path="/")
        response.delete_cookie(CSRF_COOKIE, path="/")

    def read_host(self, cookie_value: str | None) -> dict[str, Any] | None:
        if not cookie_value:
            return None
        try:
            data = _loads(self.host, cookie_value, HOST_MAX_AGE)
        except BadSignature:
            return None
        return data if isinstance(data, dict) and data.get("sub") == "host" else None

    # ---------------------------------------------------------------- player
    def issue_player(self, response: Response, game_id: str, player_id: str) -> None:
        token = self.player.dumps({"gid": game_id, "pid": player_id})
        response.set_cookie(
            PLAYER_COOKIE,
            token,
            max_age=max(3600, self.s.data_retention_hours * 3600),
            httponly=True,
            secure=self.secure,
            samesite="lax",
            path="/",
        )

    def read_player(self, cookie_value: str | None, game_id: str) -> str | None:
        """Player id, only if the signed cookie was issued for this very game (room isolation)."""
        if not cookie_value:
            return None
        try:
            data = _loads(self.player, cookie_value, max(3600, self.s.data_retention_hours * 3600))
        except BadSignature:
            return None
        if not isinstance(data, dict) or data.get("gid") != game_id:
            return None
        pid = data.get("pid")
        return pid if isinstance(pid, str) else None


def cookies_from_environ(environ: dict[str, Any]) -> dict[str, str]:
    raw = environ.get("HTTP_COOKIE", "")
    c: SimpleCookie = SimpleCookie()
    try:
        c.load(raw)
    except Exception:  # noqa: BLE001
        return {}
    return {k: v.value for k, v in c.items()}


def require_host(request: Request) -> dict[str, Any]:
    signer: Signer = request.app.state.signer
    data = signer.read_host(request.cookies.get(HOST_COOKIE))
    if data is None:
        raise HTTPException(401, {"code": "unauthenticated", "message": "Connexion présentateur requise."})
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        header = request.headers.get("x-csrf-token", "")
        if not header or not secrets.compare_digest(header, str(data.get("csrf", ""))):
            raise HTTPException(403, {"code": "csrf", "message": "Jeton CSRF invalide."})
        check_origin(request)
    return data


def check_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin is None:
        return  # same-origin non-CORS requests from some clients omit Origin; CSRF token still required
    settings: Settings = request.app.state.settings
    if origin not in settings.allowed_origins():
        raise HTTPException(403, {"code": "origin", "message": "Origine refusée."})


def client_ip(request: Request, settings: Settings) -> str:
    if settings.trust_proxy_headers:
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """In-memory sliding window (single process). Keys are never persisted."""

    def __init__(self) -> None:
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window_s: float) -> None:
        now = time.monotonic()
        q = self.hits[key]
        while q and q[0] <= now - window_s:
            q.popleft()
        if len(q) >= limit:
            raise HTTPException(
                429, {"code": "rate_limited", "message": "Trop de requêtes. Réessayez dans un instant."}
            )
        q.append(now)
        if len(self.hits) > 50_000:
            self.hits.clear()
