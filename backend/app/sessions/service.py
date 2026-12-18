"""Authoritative game service: one in-memory runtime per active game, every
transition persisted (with a monotonic revision) before it is broadcast.

Concurrency model: a single app process (enforced in app.main). Each game has an
asyncio.Lock; transitions and timers run under it. Answers are inserted under
database uniqueness constraints, so retries and races never count twice.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import json
import logging
import re
import secrets
import statistics
import time
import unicodedata
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, TypeVar

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from ..ai.base import SOURCE_LABELS, SYSTEM_LABELS, SYSTEMS, ProviderError
from ..ai.budget import Budget, load_price_table
from ..ai.factory import config_problem, make_provider
from ..ai.replay import ReplayStore
from ..ai.runner import Run
from ..config import Settings
from ..engine.packs import INSUFFICIENT, PackError, load_pack
from ..storage.db import Database
from ..storage.models import (
    AIJob,
    Answer,
    Game,
    GameEvent,
    HostAction,
    ModelCall,
    Player,
    Question,
    ToolEvent,
)
from . import cues
from .rules import (
    HIDDEN_UNTIL_TRANSFER,
    PODIUM_STEPS,
    QUESTION_ORDER,
    ROUND3,
    AnswerLite,
    State,
    check_transition,
    leaderboard,
    most_common,
    points_for,
    ranks,
)

log = logging.getLogger("bt.game")

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
AI_LATE_ALLOWANCE_S = 10.0
LEADERBOARD_AFTER = {"q1", "q2", "q3c", "q4"}
T = TypeVar("T")
NAME_RE = re.compile(r"^[\w .'\-]{2,16}$", re.UNICODE)
BLOCKED_WORDS = {
    # Small French/English list; the host can also kick or rename.
    "merde",
    "putain",
    "connard",
    "connasse",
    "salope",
    "enculé",
    "encule",
    "pute",
    "batard",
    "bâtard",
    "nique",
    "fdp",
    "ntm",
    "fuck",
    "shit",
    "bitch",
    "cunt",
    "dick",
    "asshole",
    "nazi",
    "hitler",
    "pd",
}


class Broadcaster(Protocol):
    async def emit(self, event: str, data: dict[str, Any], room: str) -> None: ...


class NullBroadcaster:
    async def emit(self, event: str, data: dict[str, Any], room: str) -> None:
        return None


class GameError(Exception):
    """User-facing error with a French message and an HTTP-like status."""

    def __init__(self, status: int, code: str, message: str, extra: dict[str, Any] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra or {}


@dataclass
class PlayerInfo:
    id: str
    name: str
    kind: str
    system: str | None
    joined_at: float
    active: bool
    pseudonym: str


@dataclass
class QInfo:
    id: str
    key: str
    idx: int
    status: str
    window_s: int
    opened_at: float | None = None
    deadline: float | None = None
    closed_at: float | None = None
    shortened: bool = False


@dataclass
class Runtime:
    id: str
    code: str
    state: str
    revision: int
    pack: dict[str, Any]
    ai_mode: str
    settings: dict[str, Any]
    q_index: int
    podium_step: int
    countdown_until: float | None
    clock_started_at: float | None
    created_at: float
    questions: dict[str, QInfo] = field(default_factory=dict)
    players: dict[str, PlayerInfo] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    timers: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    ai_tasks: dict[tuple[str, str], asyncio.Task[None]] = field(default_factory=dict)
    answer_count: Counter[str] = field(default_factory=Counter)
    ai_answered: dict[str, set[str]] = field(default_factory=dict)
    ai_status: dict[tuple[str, str], str] = field(default_factory=dict)
    results: dict[str, dict[str, Any]] = field(default_factory=dict)
    board: dict[str, Any] | None = None
    prev_ranks: dict[str, int] = field(default_factory=dict)
    prev_scores: dict[str, int] = field(default_factory=dict)
    count_flush: asyncio.Task[None] | None = None
    budget: Budget | None = None

    @property
    def qdefs(self) -> dict[str, dict[str, Any]]:
        return {q["key"]: q for q in self.pack["questions"]}

    @property
    def current_key(self) -> str | None:
        if 0 <= self.q_index < len(QUESTION_ORDER):
            return QUESTION_ORDER[self.q_index]
        return None

    @property
    def skipped_systems(self) -> set[str]:
        return set(self.settings.get("skipped_systems", []))


_EPOCH_ANCHOR = time.time() - time.monotonic()


def _now() -> float:
    """Wall-clock-like seconds that never step: anchored at process start, advanced by the
    monotonic clock. Deadlines, elapsed times and the clients' clock sync all use this."""
    return _EPOCH_ANCHOR + time.monotonic()


server_now = _now


def normalize_name(raw: str) -> str:
    name = unicodedata.normalize("NFC", " ".join(str(raw or "").split()))
    return name


def name_problem(name: str) -> str | None:
    if not NAME_RE.match(name):
        return "Le nom doit faire 2 à 16 caractères (lettres, chiffres, espace, tiret)."
    folded = unicodedata.normalize("NFKD", name.casefold())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    tokens = set(re.split(r"[\W_]+", folded))
    squashed = re.sub(r"[\W_]+", "", folded)
    if tokens & BLOCKED_WORDS or any(w in squashed for w in BLOCKED_WORDS if len(w) >= 5):
        return "Ce nom n'est pas accepté. Choisissez-en un autre."
    return None


class GameService:
    def __init__(self, db: Database, settings: Settings, broadcaster: Broadcaster | None = None):
        self.db = db
        self.s = settings
        self.bc: Broadcaster = broadcaster or NullBroadcaster()
        self.games: dict[str, Runtime] = {}
        self.by_code: dict[str, str] = {}
        self.replay_store = ReplayStore(settings.replay_dir)
        self._bg: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------------ lifecycle
    async def startup(self) -> None:
        if "anthropic" in (self.s.standard_provider, self.s.reasoning_provider):
            # Preload the SDK off the event loop so the first live question pays no import cost.
            await asyncio.to_thread(importlib.import_module, "anthropic")
        async with self.db.session() as s:
            # AI requests that were in flight when the process stopped are never re-sent.
            await s.execute(
                update(AIJob)
                .where(AIJob.status.in_(("pending", "running")))
                .values(
                    status="interrupted", error="application restarted during the request", finished_at=_now()
                )
            )
            await s.commit()
            games = (await s.execute(select(Game).where(Game.state != State.ENDED.value))).scalars().all()
        for g in games:
            rt = await self._load_runtime(g.id)
            await self._reconcile(rt)

    async def shutdown(self) -> None:
        for rt in self.games.values():
            for t in list(rt.timers.values()) + list(rt.ai_tasks.values()):
                t.cancel()
        for t in list(self._bg):
            t.cancel()

    async def _load_runtime(self, game_id: str) -> Runtime:
        async with self.db.session() as s:
            g = await s.get(Game, game_id)
            if g is None:
                raise GameError(404, "not_found", "Partie introuvable.")
            qs = (await s.execute(select(Question).where(Question.game_id == game_id))).scalars().all()
            ps = (await s.execute(select(Player).where(Player.game_id == game_id))).scalars().all()
            ans = (await s.execute(select(Answer).where(Answer.game_id == game_id))).scalars().all()
            jobs = (await s.execute(select(AIJob).where(AIJob.game_id == game_id))).scalars().all()
        rt = Runtime(
            id=g.id,
            code=g.code,
            state=g.state,
            revision=g.revision,
            pack=json.loads(g.pack_json),
            ai_mode=g.ai_mode,
            settings=json.loads(g.settings_json or "{}"),
            q_index=g.q_index,
            podium_step=g.podium_step,
            countdown_until=g.countdown_until,
            clock_started_at=g.clock_started_at,
            created_at=g.created_at.timestamp(),
        )
        for q in qs:
            rt.questions[q.key] = QInfo(
                q.id, q.key, q.idx, q.status, q.window_s, q.opened_at, q.deadline, q.closed_at, q.shortened
            )
        for p in ps:
            rt.players[p.id] = PlayerInfo(p.id, p.name, p.kind, p.system, p.joined_at, p.active, p.pseudonym)
        qkey_by_id = {q.id: q.key for q in qs}
        for a in ans:
            k = qkey_by_id.get(a.question_id)
            if k is None:
                continue
            if rt.players.get(a.player_id) and rt.players[a.player_id].kind == "human":
                rt.answer_count[k] += 1
            else:
                rt.ai_answered.setdefault(k, set()).add(rt.players[a.player_id].system or "")
        for j in jobs:
            rt.ai_status[(qkey_by_id.get(j.question_id, ""), j.system)] = j.status
        rt.budget = Budget(
            self.s.max_provider_requests, self.s.max_run_cost, load_price_table(self.s.price_table_path)
        )
        rt.budget.requests_used = sum(j.model_calls for j in jobs if j.source_mode == "live")
        self.games[rt.id] = rt
        self.by_code[rt.code] = rt.id
        # Recompute cached views for already revealed questions.
        for k, qi in rt.questions.items():
            if qi.status == "revealed" and k not in HIDDEN_UNTIL_TRANSFER:
                rt.results[k] = await self._compute_results(rt, k)
        if rt.state in (State.LEADERBOARD, State.PODIUM, State.ENDED):
            rt.board = await self._compute_board(rt)
        return rt

    async def _reconcile(self, rt: Runtime) -> None:
        """Restore timers after a restart; close windows whose deadline passed while down."""
        now = _now()
        key = rt.current_key
        if rt.state == State.QUESTION_INTRO and rt.countdown_until is not None:
            # A countdown interrupted by a restart is cancelled: the host starts it again.
            async with rt.lock:
                rt.countdown_until = None
                await self._commit_transition(rt, "countdown_reset", {})
        elif rt.state == State.QUESTION_OPEN and key:
            q = rt.questions[key]
            assert q.deadline is not None
            if q.deadline + self.s.answer_grace_ms / 1000 <= now:
                async with rt.lock:
                    await self._close(rt, key, early=False, at=q.deadline)
            else:
                self._schedule(rt, "close", q.deadline + self.s.answer_grace_ms / 1000, self._close_due)
        elif rt.state == State.QUESTION_CLOSED and key and key not in HIDDEN_UNTIL_TRANSFER:
            self._schedule(rt, "results", now + self.s.results_delay_seconds, self._auto_results)

    # ------------------------------------------------------------------ game creation
    async def active(self) -> Runtime | None:
        for rt in self.games.values():
            if rt.state != State.ENDED:
                return rt
        return None

    def runtime_by_code(self, code: str) -> Runtime:
        gid = self.by_code.get((code or "").upper())
        if gid is None or gid not in self.games:
            raise GameError(404, "not_found", "Partie introuvable. Vérifiez le code.")
        return self.games[gid]

    async def runtime_by_id(self, game_id: str) -> Runtime:
        if game_id in self.games:
            return self.games[game_id]
        return await self._load_runtime(game_id)

    async def create_game(
        self,
        pack_id: str,
        ai_mode: str,
        windows: dict[str, int] | None = None,
        replace: bool = False,
    ) -> Runtime:
        current = await self.active()
        if current is not None:
            if not replace:
                raise GameError(
                    409,
                    "active_game",
                    "Une partie est déjà en cours. Terminez-la ou confirmez la réinitialisation.",
                    {"activeCode": current.code},
                )
            await self.end_game(current, reason="reset")
        if ai_mode not in ("live", "replay", "simulation", "human_only"):
            raise GameError(400, "bad_mode", "Mode IA inconnu.")
        if ai_mode == "live":
            if self.s.ai_mode != "live":
                raise GameError(
                    400,
                    "live_disabled",
                    "Le mode IA en direct exige AI_MODE=live dans la configuration du serveur.",
                )
            problems = [p for p in (config_problem(self.s, sys_) for sys_ in SYSTEMS) if p]
            if len(problems) == len(SYSTEMS):
                raise GameError(
                    400,
                    "ai_not_configured",
                    "IA en direct non configurée : " + " ; ".join(sorted(set(problems))),
                )
        try:
            pack = await asyncio.to_thread(load_pack, pack_id)
        except (PackError, ValueError) as e:
            raise GameError(400, "bad_pack", f"Pack invalide : {e}") from e
        win = {}
        for q in pack["questions"]:
            w = int((windows or {}).get(q["key"], q["window_s"]))
            if not 5 <= w <= 180:
                raise GameError(400, "bad_window", "Chaque fenêtre doit durer entre 5 et 180 secondes.")
            q["window_s"] = w
            win[q["key"]] = w
        gid = str(uuid.uuid4())
        now = datetime.now(UTC)
        async with self.db.session() as s:
            for _ in range(20):
                code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
                exists = (await s.execute(select(Game.id).where(Game.code == code))).first()
                if not exists:
                    break
            g = Game(
                id=gid,
                code=code,
                state=State.LOBBY.value,
                revision=1,
                pack_id=pack["id"],
                pack_hash=pack["hash"],
                pack_json=json.dumps(pack, ensure_ascii=False),
                ai_mode=ai_mode,
                settings_json=json.dumps({"windows": win, "skipped_systems": []}),
                q_index=-1,
                podium_step=0,
                created_at=now,
                expires_at=now + timedelta(hours=self.s.data_retention_hours),
            )
            s.add(g)
            await s.flush()
            for i, key in enumerate(QUESTION_ORDER):
                s.add(
                    Question(
                        id=f"{gid}:{key}", game_id=gid, idx=i, key=key, status="pending", window_s=win[key]
                    )
                )
            if ai_mode != "human_only":
                for i, system in enumerate(SYSTEMS, start=1):
                    s.add(
                        Player(
                            id=f"{gid}:ai:{system}",
                            game_id=gid,
                            kind="ai",
                            system=system,
                            name=SYSTEM_LABELS[system],
                            name_key=f"~ai~{system}",
                            joined_at=_now(),
                            active=True,
                            pseudonym=f"AI{i}",
                        )
                    )
            s.add(
                GameEvent(
                    game_id=gid,
                    revision=1,
                    type="created",
                    payload_json=json.dumps({"pack": pack["id"], "mode": ai_mode}),
                    created_at=_now(),
                )
            )
            await s.commit()
        rt = await self._load_runtime(gid)
        log.info("game %s created (pack %s, mode %s)", rt.code, pack["id"], ai_mode)
        await self.broadcast(rt)
        return rt

    # ------------------------------------------------------------------ players
    async def join(self, rt: Runtime, raw_name: str) -> PlayerInfo:
        if rt.state == State.ENDED:
            raise GameError(410, "ended", "Cette partie est terminée.")
        name = normalize_name(raw_name)
        problem = name_problem(name)
        if problem:
            raise GameError(400, "bad_name", problem)
        key = name.casefold()
        taken = {p.name.casefold() for p in rt.players.values()}
        if key in taken or key in {v.casefold() for v in SYSTEM_LABELS.values()}:
            n = 2
            while f"{name} {n}".casefold() in taken:
                n += 1
            suggestion = f"{name[:13]} {n}"
            raise GameError(409, "name_taken", f"« {name} » est déjà pris.", {"suggestion": suggestion})
        pid = str(uuid.uuid4())
        humans = sum(1 for p in rt.players.values() if p.kind == "human")
        pseudo = f"P{humans + 1:02d}"
        joined = _now()
        try:
            async with self.db.session() as s:
                s.add(
                    Player(
                        id=pid,
                        game_id=rt.id,
                        kind="human",
                        system=None,
                        name=name,
                        name_key=key,
                        joined_at=joined,
                        active=True,
                        pseudonym=pseudo,
                    )
                )
                await s.commit()
        except IntegrityError as e:
            raise GameError(
                409, "name_taken", f"« {name} » est déjà pris.", {"suggestion": f"{name[:13]} 2"}
            ) from e
        info = PlayerInfo(pid, name, "human", None, joined, True, pseudo)
        rt.players[pid] = info
        await self._emit_participants(rt)
        return info

    def humans(self, rt: Runtime) -> list[PlayerInfo]:
        return [p for p in rt.players.values() if p.kind == "human" and p.active]

    def eligible(self, rt: Runtime, p: PlayerInfo, key: str) -> bool:
        if p.kind != "human" or not p.active:
            return False
        q = rt.questions[key]
        ref = q.opened_at if q.opened_at is not None else _now()
        if p.joined_at >= ref:
            return False  # late joiners start on the next eligible round
        if key in ROUND3:
            q3a = rt.questions["q3a"]
            if q3a.opened_at is not None and p.joined_at >= q3a.opened_at:
                return False  # the round-03 cohort is frozen before its initial phase
        return True

    def eligible_count(self, rt: Runtime, key: str) -> int:
        return sum(1 for p in rt.players.values() if self.eligible(rt, p, key))

    # ------------------------------------------------------------------ answers
    async def submit(
        self,
        rt: Runtime,
        player_id: str,
        question_key: str,
        choice: str,
        confidence: int | None,
        request_id: str,
    ) -> dict[str, Any]:
        received = _now()
        if (
            not isinstance(request_id, str)
            or not (8 <= len(request_id) <= 64)
            or not re.match(r"^[\w\-]+$", request_id)
        ):
            raise GameError(400, "bad_request_id", "Identifiant de requête invalide.")
        p = rt.players.get(player_id)
        if p is None or p.kind != "human":
            raise GameError(403, "not_player", "Joueur inconnu pour cette partie.")
        # Idempotent retry: same request id returns the first receipt.
        async with self.db.session() as s:
            prev = (
                await s.execute(select(Answer).where(Answer.request_id == request_id))
            ).scalar_one_or_none()
        if prev is not None:
            if prev.player_id != player_id:
                raise GameError(409, "request_conflict", "Requête déjà utilisée.")
            prev_key = next((k for k, q in rt.questions.items() if q.id == prev.question_id), question_key)
            return self._receipt(prev, prev_key)
        if not p.active:
            raise GameError(403, "kicked", "Vous avez été retiré de la partie.")
        if question_key not in rt.questions:
            raise GameError(400, "bad_question", "Question inconnue.")
        if rt.state != State.QUESTION_OPEN or rt.current_key != question_key:
            raise GameError(409, "closed", "Cette question n'accepte plus de réponses.")
        q = rt.questions[question_key]
        assert q.deadline is not None and q.opened_at is not None
        if received > q.deadline + self.s.answer_grace_ms / 1000:
            raise GameError(409, "late", "Trop tard : le temps est écoulé.")
        if not self.eligible(rt, p, question_key):
            raise GameError(403, "not_eligible", "Vous jouerez à partir de la prochaine question.")
        qd = rt.qdefs[question_key]
        letters = {o["letter"]: o for o in qd["options"]}
        if choice not in letters:
            raise GameError(400, "bad_choice", "Choix invalide.")
        if qd["confidence"]:
            if (
                confidence is None
                or isinstance(confidence, bool)
                or not isinstance(confidence, int)
                or not 0 <= confidence <= 100
            ):
                raise GameError(400, "bad_confidence", "Indiquez votre confiance (0 à 100 %).")
        else:
            confidence = None
        status = INSUFFICIENT if letters[choice]["kind"] == INSUFFICIENT else "answer"
        elapsed = max(0, int((received - q.opened_at) * 1000))
        correct = None if qd["correct"] is None else choice == qd["correct"]
        pts = points_for(bool(correct), elapsed, q.window_s, qd["scored"])
        row = Answer(
            game_id=rt.id,
            question_id=q.id,
            player_id=player_id,
            request_id=request_id,
            choice=choice,
            status=status,
            confidence=confidence,
            received_at=received,
            elapsed_ms=elapsed,
            correct=correct,
            points=pts,
            late=False,
            source="human",
        )
        try:
            async with self.db.writer() as s:
                s.add(row)
                await s.commit()
        except IntegrityError:
            async with self.db.session() as s:
                existing = (
                    await s.execute(
                        select(Answer).where(Answer.player_id == player_id, Answer.question_id == q.id)
                    )
                ).scalar_one_or_none()
                if existing is None:
                    existing = (
                        await s.execute(select(Answer).where(Answer.request_id == request_id))
                    ).scalar_one_or_none()
            if existing is None:
                raise GameError(409, "conflict", "Réponse non enregistrée, réessayez.") from None
            if existing.request_id == request_id:
                return self._receipt(existing, question_key)
            raise GameError(
                409,
                "already_answered",
                "Vous avez déjà répondu à cette question.",
                {"receipt": self._receipt(existing, question_key)},
            ) from None
        rt.answer_count[question_key] += 1
        self._schedule_count_flush(rt)
        await self.bc.emit(
            "my_answer",
            self._envelope(rt, {"receipt": self._receipt(row, question_key)}),
            f"player:{player_id}",
        )
        return self._receipt(row, question_key)

    @staticmethod
    def _receipt(a: Answer, question_key: str) -> dict[str, Any]:
        return {
            "receiptId": f"R-{a.id}",
            "questionKey": question_key,
            "choice": a.choice,
            "confidence": a.confidence,
            "receivedAt": a.received_at,
            "requestId": a.request_id,
        }

    def _ai_total(self, rt: Runtime) -> int:
        return (
            0 if rt.ai_mode == "human_only" else len([s_ for s_ in SYSTEMS if s_ not in rt.skipped_systems])
        )

    def _schedule_count_flush(self, rt: Runtime) -> None:
        if rt.count_flush is not None and not rt.count_flush.done():
            return

        async def flush() -> None:
            await asyncio.sleep(0.2)
            key = rt.current_key
            if key is None:
                return
            data = self._envelope(
                rt,
                {
                    "questionKey": key,
                    "count": rt.answer_count[key],
                    "eligible": self.eligible_count(rt, key),
                    "aiAnswered": len(rt.ai_answered.get(key, set())),
                    "aiTotal": self._ai_total(rt),
                },
            )
            await self.bc.emit("submission_count", data, f"screens:{rt.id}")
            await self.bc.emit("submission_count", data, f"host:{rt.id}")

        rt.count_flush = asyncio.create_task(flush())

    # ------------------------------------------------------------------ host actions
    async def host_action(
        self,
        rt: Runtime,
        action: str,
        expected_revision: int | None,
        request_id: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params = params or {}
        if not isinstance(request_id, str) or not 8 <= len(request_id) <= 64:
            raise GameError(400, "bad_request_id", "Identifiant de requête invalide.")
        async with rt.lock:
            async with self.db.session() as s:
                dup = await s.get(HostAction, request_id)
            if dup is not None:
                return {"duplicate": True, "revision": rt.revision}
            if expected_revision is not None and expected_revision != rt.revision:
                raise GameError(409, "stale", "L'état a changé : rechargement.", {"revision": rt.revision})
            await self._apply(rt, action, params)
            async with self.db.session() as s:
                s.add(
                    HostAction(
                        request_id=request_id,
                        game_id=rt.id,
                        action=action,
                        revision=rt.revision,
                        created_at=_now(),
                    )
                )
                await s.commit()
        await self.broadcast(rt)
        return {"duplicate": False, "revision": rt.revision}

    def natural_next(self, rt: Runtime) -> str | None:
        st = State(rt.state)
        key = rt.current_key
        if st == State.LOBBY:
            return "start"
        if st == State.QUESTION_INTRO:
            return None if rt.countdown_until else "open"
        if st == State.QUESTION_OPEN:
            return None
        if st == State.QUESTION_CLOSED:
            return "next_question" if key in HIDDEN_UNTIL_TRANSFER else "results"
        if st == State.RESULTS:
            return "leaderboard"
        if st == State.LEADERBOARD:
            return "next_question"
        if st == State.PODIUM:
            return "podium_next" if rt.podium_step < PODIUM_STEPS else "end"
        return None

    async def _apply(self, rt: Runtime, action: str, params: dict[str, Any]) -> None:
        if action == "advance":
            nxt = self.natural_next(rt)
            if nxt is None:
                raise GameError(409, "no_next", "Rien à faire pour l'instant.")
            action = nxt
        st = State(rt.state)
        if action == "start":
            check_transition(st, State.QUESTION_INTRO)
            rt.q_index = 0
            rt.state = State.QUESTION_INTRO.value
            if rt.clock_started_at is None:
                rt.clock_started_at = _now()
            await self._commit_transition(rt, "start", {})
        elif action == "open":
            if st != State.QUESTION_INTRO or rt.countdown_until is not None:
                raise GameError(409, "bad_state", "La question ne peut pas être lancée maintenant.")
            rt.countdown_until = _now() + self.s.countdown_seconds
            await self._commit_transition(rt, "countdown", {"until": rt.countdown_until})
            self._schedule(rt, "open", rt.countdown_until, self._open_due)
        elif action == "lock":
            if st != State.QUESTION_OPEN:
                raise GameError(409, "bad_state", "Aucune question ouverte.")
            key = rt.current_key
            assert key
            await self._close(rt, key, early=True, at=_now())
        elif action == "results":
            if st != State.QUESTION_CLOSED:
                raise GameError(409, "bad_state", "Les résultats ne sont pas disponibles.")
            await self._reveal(rt)
        elif action == "leaderboard":
            check_transition(st, State.LEADERBOARD)
            rt.board = await self._compute_board(rt)
            rt.state = State.LEADERBOARD.value
            await self._commit_transition(rt, "leaderboard", {})
        elif action == "next_question":
            if st not in (State.LEADERBOARD, State.QUESTION_CLOSED):
                raise GameError(409, "bad_state", "Impossible de passer à la question suivante maintenant.")
            await self._goto_next(rt)
        elif action == "skip_question":
            if st not in (State.QUESTION_INTRO, State.QUESTION_OPEN, State.QUESTION_CLOSED):
                raise GameError(409, "bad_state", "Aucune question à passer.")
            key = rt.current_key
            assert key
            self._cancel_timer(rt, "open")
            self._cancel_timer(rt, "close")
            self._cancel_timer(rt, "results")
            rt.countdown_until = None
            for (k, _system), t in list(rt.ai_tasks.items()):
                if k == key:
                    t.cancel()
            q = rt.questions[key]
            q.status = "skipped"
            if q.opened_at is not None and q.closed_at is None:
                q.closed_at = _now()
                q.shortened = True
            await self._save_question(q)
            await self._goto_next(rt, event="skip_question")
        elif action == "skip_system":
            system = params.get("system")
            if system not in SYSTEMS:
                raise GameError(400, "bad_system", "Système inconnu.")
            skipped = rt.skipped_systems | {system}
            rt.settings["skipped_systems"] = sorted(skipped)
            key = rt.current_key
            if key and (key, system) in rt.ai_tasks:
                rt.ai_tasks[(key, system)].cancel()
            await self._commit_transition(rt, "skip_system", {"system": system})
        elif action == "podium_next":
            if st != State.PODIUM or rt.podium_step >= PODIUM_STEPS:
                raise GameError(409, "bad_state", "Podium terminé.")
            rt.podium_step += 1
            await self._commit_transition(rt, "podium_step", {"step": rt.podium_step})
        elif action == "end":
            await self._end(rt, "end")
        elif action == "kick":
            pid = params.get("playerId")
            p = rt.players.get(pid) if isinstance(pid, str) else None
            if p is None or p.kind != "human":
                raise GameError(404, "no_player", "Joueur introuvable.")
            p.active = False
            async with self.db.session() as s:
                await s.execute(update(Player).where(Player.id == p.id).values(active=False))
                await s.commit()
            await self._commit_transition(rt, "kick", {"player": p.pseudonym})
            await self.bc.emit("kicked", self._envelope(rt, {}), f"player:{p.id}")
        elif action == "rename":
            pid = params.get("playerId")
            p = rt.players.get(pid) if isinstance(pid, str) else None
            if p is None or p.kind != "human":
                raise GameError(404, "no_player", "Joueur introuvable.")
            name = normalize_name(params.get("name", ""))
            problem = name_problem(name)
            if problem:
                raise GameError(400, "bad_name", problem)
            if name.casefold() in {x.name.casefold() for x in rt.players.values() if x.id != p.id}:
                raise GameError(409, "name_taken", "Nom déjà pris.")
            p.name = name
            async with self.db.session() as s:
                await s.execute(
                    update(Player).where(Player.id == p.id).values(name=name, name_key=name.casefold())
                )
                await s.commit()
            await self._commit_transition(rt, "rename", {"player": p.pseudonym})
        elif action == "start_clock":
            rt.clock_started_at = _now()
            await self._commit_transition(rt, "clock", {})
        else:
            raise GameError(400, "bad_action", "Action inconnue.")

    async def _goto_next(self, rt: Runtime, event: str = "next_question") -> None:
        if rt.q_index + 1 < len(QUESTION_ORDER):
            rt.q_index += 1
            rt.state = State.QUESTION_INTRO.value
            rt.countdown_until = None
            rt.results.pop(rt.current_key or "", None)
            await self._commit_transition(rt, event, {"to": rt.current_key})
        else:
            rt.board = await self._compute_board(rt)
            rt.state = State.PODIUM.value
            rt.podium_step = 0
            await self._commit_transition(rt, "podium", {})

    def _schedule(self, rt: Runtime, name: str, at: float, fn: Any) -> None:
        self._cancel_timer(rt, name)

        async def runner() -> None:
            try:
                await asyncio.sleep(max(0.0, at - _now()))
                await fn(rt)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("timer %s failed for game %s", name, rt.code)

        rt.timers[name] = asyncio.create_task(runner())

    def _cancel_timer(self, rt: Runtime, name: str) -> None:
        t = rt.timers.pop(name, None)
        if t is not None and t is not asyncio.current_task():
            t.cancel()

    async def _open_due(self, rt: Runtime) -> None:
        async with rt.lock:
            rt.timers.pop("open", None)
            if rt.state != State.QUESTION_INTRO or rt.countdown_until is None:
                return
            key = rt.current_key
            assert key
            q = rt.questions[key]
            now = _now()
            q.opened_at = now
            q.deadline = now + q.window_s
            q.status = "open"
            rt.countdown_until = None
            rt.state = State.QUESTION_OPEN.value
            await self._save_question(q)
            await self._commit_transition(rt, "phase_opened", {"key": key, "deadline": q.deadline})
            self._schedule(rt, "close", q.deadline + self.s.answer_grace_ms / 1000, self._close_due)
            await self._start_ai(rt, key)
        await self.broadcast(rt)

    async def _close_due(self, rt: Runtime) -> None:
        async with rt.lock:
            rt.timers.pop("close", None)
            key = rt.current_key
            if rt.state != State.QUESTION_OPEN or key is None:
                return
            q = rt.questions[key]
            await self._close(rt, key, early=False, at=q.deadline or _now())
        await self.broadcast(rt)

    async def _close(self, rt: Runtime, key: str, early: bool, at: float) -> None:
        check_transition(State(rt.state), State.QUESTION_CLOSED)
        self._cancel_timer(rt, "close")
        q = rt.questions[key]
        q.closed_at = at
        q.status = "closed"
        if early:
            q.shortened = True  # original deadline is kept; the same cut applies to everyone
        rt.state = State.QUESTION_CLOSED.value
        await self._save_question(q)
        await self._commit_transition(rt, "phase_locked", {"key": key, "shortened": q.shortened})
        if key not in HIDDEN_UNTIL_TRANSFER:
            self._schedule(rt, "results", _now() + self.s.results_delay_seconds, self._auto_results)

    async def _auto_results(self, rt: Runtime) -> None:
        async with rt.lock:
            rt.timers.pop("results", None)
            if rt.state != State.QUESTION_CLOSED or rt.current_key in HIDDEN_UNTIL_TRANSFER:
                return
            await self._reveal(rt)
        await self.broadcast(rt)

    async def _reveal(self, rt: Runtime) -> None:
        key = rt.current_key
        assert key
        check_transition(State(rt.state), State.RESULTS)
        self._cancel_timer(rt, "results")
        keys = [key] if key != "q3c" else list(ROUND3)
        for k in keys:
            q = rt.questions[k]
            if q.status != "skipped":
                q.status = "revealed"
                await self._save_question(q)
        rt.results[key] = await self._compute_results(rt, key)
        rt.state = State.RESULTS.value
        await self._commit_transition(rt, "round_revealed", {"key": key})

    async def _end(self, rt: Runtime, reason: str) -> None:
        for t in list(rt.timers.values()):
            if t is not asyncio.current_task():
                t.cancel()
        rt.timers.clear()
        for t in rt.ai_tasks.values():
            t.cancel()
        if rt.board is None:
            rt.board = await self._compute_board(rt)
        rt.state = State.ENDED.value
        rt.countdown_until = None
        async with self.db.session() as s:
            g = await s.get(Game, rt.id)
            assert g
            g.ended_at = datetime.now(UTC)
            g.expires_at = datetime.now(UTC) + timedelta(hours=self.s.data_retention_hours)
            await s.commit()
        await self._commit_transition(rt, "session_ended", {"reason": reason})

    async def end_game(self, rt: Runtime, reason: str = "end") -> None:
        async with rt.lock:
            if rt.state != State.ENDED:
                await self._end(rt, reason)
        await self.broadcast(rt)

    async def delete_game(self, rt: Runtime) -> None:
        if rt.state != State.ENDED:
            raise GameError(409, "active", "Terminez la partie avant de supprimer ses données.")
        async with self.db.session() as s:
            job_ids = (await s.execute(select(AIJob.id).where(AIJob.game_id == rt.id))).scalars().all()
            if job_ids:
                await s.execute(
                    delete(ModelCall).where(ModelCall.owner_kind == "ai_job", ModelCall.owner_id.in_(job_ids))
                )
                await s.execute(
                    delete(ToolEvent).where(ToolEvent.owner_kind == "ai_job", ToolEvent.owner_id.in_(job_ids))
                )
            for model in (Answer, AIJob, HostAction, GameEvent, Player, Question):
                await s.execute(delete(model).where(model.game_id == rt.id))  # type: ignore[attr-defined]
            await s.execute(delete(Game).where(Game.id == rt.id))
            await s.commit()
        self.games.pop(rt.id, None)
        self.by_code.pop(rt.code, None)

    async def cleanup_expired(self) -> int:
        now = datetime.now(UTC)
        async with self.db.session() as s:
            ids = (
                (
                    await s.execute(
                        select(Game.id).where(Game.state == State.ENDED.value, Game.expires_at < now)
                    )
                )
                .scalars()
                .all()
            )
        n = 0
        for gid in ids:
            rt = await self.runtime_by_id(gid)
            await self.delete_game(rt)
            n += 1
        return n

    async def _commit_transition(self, rt: Runtime, event: str, payload: dict[str, Any]) -> None:
        rt.revision += 1
        async with self.db.session() as s:
            g = await s.get(Game, rt.id)
            assert g is not None
            g.state = rt.state
            g.revision = rt.revision
            g.q_index = rt.q_index
            g.podium_step = rt.podium_step
            g.countdown_until = rt.countdown_until
            g.clock_started_at = rt.clock_started_at
            g.settings_json = json.dumps(rt.settings)
            s.add(
                GameEvent(
                    game_id=rt.id,
                    revision=rt.revision,
                    type=event,
                    payload_json=json.dumps(payload),
                    created_at=_now(),
                )
            )
            await s.commit()

    async def _save_question(self, q: QInfo) -> None:
        async with self.db.session() as s:
            await s.execute(
                update(Question)
                .where(Question.id == q.id)
                .values(
                    status=q.status,
                    opened_at=q.opened_at,
                    deadline=q.deadline,
                    closed_at=q.closed_at,
                    shortened=q.shortened,
                )
            )
            await s.commit()

    # ------------------------------------------------------------------ AI contestants
    def ai_payload(
        self, rt: Runtime, key: str, system: str, previous: dict[str, Any] | None
    ) -> dict[str, Any]:
        return ai_payload(rt.qdefs[key], key, previous)

    async def _start_ai(self, rt: Runtime, key: str) -> None:
        if rt.ai_mode == "human_only":
            return
        q = rt.questions[key]
        for system in SYSTEMS:
            if system in rt.skipped_systems:
                rt.ai_status[(key, system)] = "unavailable"
                continue
            try:
                async with self.db.session() as s:
                    job = AIJob(
                        game_id=rt.id,
                        question_id=q.id,
                        system=system,
                        attempt=1,
                        status="running",
                        source_mode=rt.ai_mode,
                        started_at=q.opened_at,
                    )
                    s.add(job)
                    await s.commit()
                    job_id = job.id
            except IntegrityError:
                continue  # already started once for this phase: never bill twice
            rt.ai_status[(key, system)] = "running"
            rt.ai_tasks[(key, system)] = asyncio.create_task(self._run_ai(rt, key, system, job_id))

    async def _previous_ai_answer(self, rt: Runtime, system: str) -> dict[str, Any] | None:
        async with self.db.session() as s:
            j = (
                await s.execute(
                    select(AIJob).where(
                        AIJob.question_id == rt.questions["q3a"].id,
                        AIJob.system == system,
                        AIJob.attempt == 1,
                    )
                )
            ).scalar_one_or_none()
        if j is None or j.choice is None:
            return None
        out: dict[str, Any] = {"choice": j.choice}
        if j.confidence is not None:
            out["confidence"] = j.confidence
        return out

    async def _run_ai(self, rt: Runtime, key: str, system: str, job_id: int) -> None:
        q = rt.questions[key]
        assert q.deadline is not None
        previous = await self._previous_ai_answer(rt, system) if key == "q3b" else None
        payload = self.ai_payload(rt, key, system, previous)
        run: Run | None = None
        provider_name, model, settings = "", "", {}
        try:
            provider = make_provider(self.s, system, rt.ai_mode, replay_store=self.replay_store)
            provider_name, model, settings = provider.provider_name, provider.model, provider.settings()
            limit = max(1.0, q.deadline - _now()) + AI_LATE_ALLOWANCE_S
            if system == "agent":
                limit = min(limit, self.s.agent_time_limit_seconds + AI_LATE_ALLOWANCE_S)
            run = Run(
                provider,
                payload,
                "choice",
                time_limit=limit,
                model_timeout=self.s.model_timeout_seconds,
                budget=rt.budget,
                max_tool_calls=self.s.max_tool_calls,
            )
            outcome = await run.run(system)
        except ProviderError as e:
            from ..ai.base import Outcome

            outcome = Outcome(status="unavailable", error=str(e))
        except asyncio.CancelledError:
            from ..ai.base import Outcome

            outcome = run.out if run is not None else Outcome(status="cancelled")
            outcome.status = "cancelled"
            outcome.error = outcome.error or "cancelled by the presenter or end of phase"
            with contextlib.suppress(Exception):
                await asyncio.shield(
                    self._record_ai(rt, key, system, job_id, outcome, _now(), provider_name, model, settings)
                )
            raise
        await self._record_ai(rt, key, system, job_id, outcome, _now(), provider_name, model, settings)

    async def _record_ai(
        self,
        rt: Runtime,
        key: str,
        system: str,
        job_id: int,
        outcome: Any,
        received: float,
        provider_name: str,
        model: str,
        settings: dict[str, Any],
    ) -> None:
        q = rt.questions[key]
        assert q.deadline is not None and q.opened_at is not None
        qd = rt.qdefs[key]
        late = received > q.deadline + self.s.answer_grace_ms / 1000
        status = outcome.status
        if status in ("answer", "uncertain") and late:
            status = "late"
        source = rt.ai_mode
        async with self.db.session() as s:
            job = await s.get(AIJob, job_id)
            assert job is not None
            job.status = status
            job.provider = provider_name
            job.model = model
            job.settings_json = json.dumps(settings)
            job.finished_at = received
            job.latency_ms = outcome.latency_ms
            job.choice = outcome.choice
            job.confidence = outcome.confidence
            job.usage_json = json.dumps(outcome.usage())
            job.model_calls = outcome.model_calls
            job.tool_calls = outcome.tool_calls
            job.error = (outcome.error or "")[:500] or None
            job.trace_json = json.dumps(outcome.trace)
            job.recorded_at = outcome.recorded_at
            job.prompt_hash = outcome.calls[0].request_hash if outcome.calls else ""
            for c in outcome.calls:
                s.add(
                    ModelCall(
                        owner_kind="ai_job",
                        owner_id=job_id,
                        seq=c.seq,
                        provider=c.provider,
                        model=c.model,
                        source_mode=c.source_mode,
                        request_hash=c.request_hash,
                        request_json=json.dumps(c.request),
                        response_json=json.dumps(c.response) if c.response is not None else "",
                        status=c.status,
                        latency_ms=c.latency_ms,
                        usage_json=json.dumps(c.usage),
                        created_at=datetime.now(UTC),
                    )
                )
            for t in outcome.tools:
                s.add(
                    ToolEvent(
                        owner_kind="ai_job",
                        owner_id=job_id,
                        seq=t.seq,
                        tool=t.tool,
                        args_json=json.dumps(t.args),
                        result_json=json.dumps(t.result),
                        status=t.status,
                        elapsed_ms=t.elapsed_ms,
                    )
                )
            if outcome.choice is not None and outcome.status in ("answer", "uncertain"):
                elapsed = max(0, int((received - q.opened_at) * 1000))
                correct = None if qd["correct"] is None else outcome.choice == qd["correct"]
                pts = 0 if late else points_for(bool(correct), elapsed, q.window_s, qd["scored"])
                s.add(
                    Answer(
                        game_id=rt.id,
                        question_id=q.id,
                        player_id=f"{rt.id}:ai:{system}",
                        request_id=f"ai-{job_id}",
                        choice=outcome.choice,
                        status=outcome.response_status or "answer",
                        confidence=outcome.confidence,
                        received_at=received,
                        elapsed_ms=elapsed,
                        correct=correct,
                        points=pts,
                        late=late,
                        source=source,
                    )
                )
            try:
                await s.commit()
            except IntegrityError:
                await s.rollback()
                log.warning("duplicate AI answer ignored for %s/%s", key, system)
        rt.ai_status[(key, system)] = status
        rt.ai_tasks.pop((key, system), None)
        if outcome.choice is not None and status in ("answer", "uncertain"):
            rt.ai_answered.setdefault(key, set()).add(system)
        if rt.results.get(key) is not None or (key in ROUND3 and rt.results.get("q3c") is not None):
            # Late arrival after the reveal: refresh the comparison (shown separately as late).
            async with rt.lock:
                rk = "q3c" if key in ROUND3 and "q3c" in rt.results else key
                rt.results[rk] = await self._compute_results(rt, rk)
            await self.broadcast(rt)
        else:
            self._schedule_count_flush(rt)
            await self.bc.emit(
                "host_ai",
                self._envelope(rt, {"key": key, "system": system, "status": status}),
                f"host:{rt.id}",
            )

    # ------------------------------------------------------------------ results
    async def _answers(self, rt: Runtime) -> list[Answer]:
        async with self.db.session() as s:
            return list((await s.execute(select(Answer).where(Answer.game_id == rt.id))).scalars().all())

    async def _jobs(self, rt: Runtime) -> list[AIJob]:
        async with self.db.session() as s:
            return list((await s.execute(select(AIJob).where(AIJob.game_id == rt.id))).scalars().all())

    def _stage(self, rt: Runtime, key: str, answers: list[Answer], jobs: list[AIJob]) -> dict[str, Any]:
        qd = rt.qdefs[key]
        q = rt.questions[key]
        human_ans = [
            a
            for a in answers
            if a.question_id == q.id
            and a.source == "human"
            and rt.players.get(a.player_id)
            and rt.players[a.player_id].active
        ]
        counts = Counter(a.choice for a in human_ans)
        ais: list[dict[str, Any]] = []
        for system in SYSTEMS:
            job = next((j for j in jobs if j.question_id == q.id and j.system == system), None)
            if rt.ai_mode == "human_only":
                break
            if job is None:
                ais.append(
                    {
                        "system": system,
                        "label": SYSTEM_LABELS[system],
                        "status": "unavailable",
                        "source": rt.ai_mode,
                        "sourceLabel": SOURCE_LABELS.get(rt.ai_mode, rt.ai_mode),
                    }
                )
                continue
            correct = None if (job.choice is None or qd["correct"] is None) else job.choice == qd["correct"]
            elapsed = None
            if job.finished_at and q.opened_at and job.choice:
                elapsed = int((job.finished_at - q.opened_at) * 1000)
            ais.append(
                {
                    "system": system,
                    "label": SYSTEM_LABELS[system],
                    "status": job.status,
                    "choice": job.choice,
                    "correct": correct,
                    "elapsedMs": elapsed,
                    "late": job.status == "late",
                    "confidence": job.confidence,
                    "modelCalls": job.model_calls,
                    "toolCalls": job.tool_calls,
                    "source": job.source_mode,
                    "sourceLabel": SOURCE_LABELS.get(job.source_mode, job.source_mode),
                    "model": job.model,
                    "recordedAt": job.recorded_at,
                    "error": _public_error(job.status),
                    "trace": _public_trace(json.loads(job.trace_json or "[]")) if system == "agent" else None,
                }
            )
        times = [a.elapsed_ms for a in human_ans]
        letters = [a.choice for a in human_ans]
        return {
            "key": key,
            "phaseLabel": qd["phase_label"],
            "correct": qd["correct"],
            "scored": qd["scored"],
            "skipped": q.status == "skipped",
            "shortened": q.shortened,
            "options": [
                {"letter": o["letter"], "kind": o["kind"], "grid": o["grid"], "label": o["label"]}
                for o in qd["options"]
            ],
            "examples": qd["examples"],
            "test": qd["test"],
            "counts": {L: counts.get(L, 0) for L in "ABCD"},
            "responses": len(human_ans),
            "eligible": self.eligible_count(rt, key),
            "classAnswer": most_common(letters),
            "medianTimeMs": int(statistics.median(times)) if times else None,
            "insufficient": sum(1 for a in human_ans if a.status == INSUFFICIENT),
            "meanConfidence": round(
                statistics.mean([a.confidence for a in human_ans if a.confidence is not None]), 1
            )
            if any(a.confidence is not None for a in human_ans)
            else None,
            "ais": ais,
        }

    async def _compute_results(self, rt: Runtime, key: str) -> dict[str, Any]:
        answers = await self._answers(rt)
        jobs = await self._jobs(rt)
        qd = rt.qdefs[key]
        out = self._stage(rt, key, answers, jobs)
        out["rule"] = qd["reveal"].get("rule")
        out["steps"] = qd["reveal"].get("steps")
        out["roundLabel"] = qd["round_label"]
        if key == "q4":
            out["discussion"] = rt.pack["discussion"]["q4"]
        if key == "q3c":
            out["stages"] = [self._stage(rt, k, answers, jobs) for k in ROUND3]
            out["revision"] = self._revision_stats(rt, answers)
        return out

    def _revision_stats(self, rt: Runtime, answers: list[Answer]) -> dict[str, Any]:
        qa, qb = rt.questions["q3a"], rt.questions["q3b"]
        target = rt.qdefs["q3b"]["correct"]
        a_by = {a.player_id: a for a in answers if a.question_id == qa.id and a.source == "human"}
        b_by = {a.player_id: a for a in answers if a.question_id == qb.id and a.source == "human"}
        paired = [pid for pid in a_by if pid in b_by]
        changed = sum(1 for pid in paired if a_by[pid].choice != b_by[pid].choice)
        return {
            "cohort": self.eligible_count(rt, "q3a"),
            "initialResponses": len(a_by),
            "revisionResponses": len(b_by),
            "paired": len(paired),
            "changed": changed,
            "initialInsufficient": sum(1 for a in a_by.values() if a.status == INSUFFICIENT),
            "targetBefore": sum(1 for pid in paired if a_by[pid].choice == target),
            "targetAfter": sum(1 for pid in paired if b_by[pid].choice == target),
            "dropouts": len([pid for pid in a_by if pid not in b_by]),
        }

    async def _compute_board(self, rt: Runtime) -> dict[str, Any]:
        answers = await self._answers(rt)
        qkey = {q.id: k for k, q in rt.questions.items()}
        revealed = {k for k, q in rt.questions.items() if q.status == "revealed" and rt.qdefs[k]["scored"]}
        lite = [
            AnswerLite(
                a.player_id,
                qkey[a.question_id],
                a.points,
                a.elapsed_ms,
                a.correct,
                a.late,
                rt.qdefs[qkey[a.question_id]]["scored"],
            )
            for a in answers
            if a.question_id in qkey
            and (rt.players.get(a.player_id) is None or rt.players[a.player_id].active)
        ]
        players = [(p.id, p.name, p.kind, p.system) for p in rt.players.values() if p.active]
        rows = leaderboard(players, lite, revealed)
        rk = ranks(rows)
        out_rows = []
        for r in rows:
            out_rows.append(
                {
                    "id": r.player_id,
                    "name": r.name,
                    "kind": r.kind,
                    "system": r.system,
                    "score": r.score,
                    "correct": r.correct,
                    "rank": rk[r.player_id],
                    "prevRank": rt.prev_ranks.get(r.player_id),
                    "gained": r.score - rt.prev_scores.get(r.player_id, 0),
                }
            )
        rt.prev_ranks = dict(rk)
        rt.prev_scores = {r.player_id: r.score for r in rows}
        human_scores = [r.score for r in rows if r.kind == "human"]
        summary = {
            "humans": len(human_scores),
            "bestHuman": next(
                (
                    {"name": r["name"], "score": r["score"], "rank": r["rank"]}
                    for r in out_rows
                    if r["kind"] == "human"
                ),
                None,
            ),
            "classAverage": round(statistics.mean(human_scores)) if human_scores else None,
            "ais": [
                {"system": r["system"], "label": r["name"], "score": r["score"], "rank": r["rank"]}
                for r in out_rows
                if r["kind"] == "ai"
            ],
            "questionsScored": sorted(revealed, key=QUESTION_ORDER.index),
            "aiSource": SOURCE_LABELS.get(rt.ai_mode, rt.ai_mode),
        }
        return {"rows": out_rows, "summary": summary}

    # ------------------------------------------------------------------ views
    def _envelope(self, rt: Runtime, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "gameId": rt.code,
            "eventId": uuid.uuid4().hex,
            "phaseId": rt.current_key,
            "revision": rt.revision,
            "serverTime": _now(),
            **data,
        }

    def join_url(self) -> str:
        return self.s.public_base_url.rstrip("/") + "/"

    def _public_question(self, rt: Runtime) -> dict[str, Any] | None:
        key = rt.current_key
        if key is None or rt.state in (State.LOBBY, State.PODIUM, State.ENDED, State.LEADERBOARD):
            return None
        qd = rt.qdefs[key]
        q = rt.questions[key]
        base: dict[str, Any] = {
            "key": key,
            "index": rt.q_index,
            "total": len(QUESTION_ORDER),
            "roundId": qd["round_id"],
            "phaseId": qd["phase_id"],
            "roundLabel": qd["round_label"],
            "phaseLabel": qd["phase_label"],
            "instruction": qd["instruction"],
            "windowS": q.window_s,
            "confidence": qd["confidence"],
            "scored": qd["scored"],
            "countdownUntil": rt.countdown_until,
            "openedAt": q.opened_at,
            "deadline": q.deadline,
            "closedAt": q.closed_at,
            "shortened": q.shortened,
        }
        if rt.state in (State.QUESTION_OPEN, State.QUESTION_CLOSED, State.RESULTS):
            # Evidence for this phase only; never the correct letter, rule labels or programs.
            base["examples"] = [
                {k: v for k, v in ex.items() if k in ("input", "output", "skill", "new")}
                for ex in qd["examples"]
            ]
            base["test"] = qd["test"]
            base["options"] = [
                {"letter": o["letter"], "kind": o["kind"], "grid": o["grid"]} for o in qd["options"]
            ]
            base["answerCount"] = rt.answer_count[key]
            base["eligible"] = self.eligible_count(rt, key)
            base["aiAnswered"] = len(rt.ai_answered.get(key, set()))
        return base

    def _ai_roster(self, rt: Runtime) -> list[dict[str, Any]]:
        if rt.ai_mode == "human_only":
            return []
        return [
            {
                "system": s,
                "label": SYSTEM_LABELS[s],
                "skipped": s in rt.skipped_systems,
                "sourceLabel": SOURCE_LABELS.get(rt.ai_mode, rt.ai_mode),
            }
            for s in SYSTEMS
        ]

    def screen_view(self, rt: Runtime) -> dict[str, Any]:
        st = State(rt.state)
        humans = self.humans(rt)
        view: dict[str, Any] = {
            "role": "screen",
            "code": rt.code,
            "state": rt.state,
            "revision": rt.revision,
            "serverTime": _now(),
            "packTitle": rt.pack.get("title"),
            "aiMode": rt.ai_mode,
            "aiModeLabel": {
                "live": "IA en direct",
                "replay": "Exécution enregistrée",
                "simulation": "Simulation",
                "human_only": "Humains seulement",
            }[rt.ai_mode],
            "joinUrl": self.join_url(),
            "players": {
                "count": len(humans),
                "names": [p.name for p in sorted(humans, key=lambda p: p.joined_at)][-60:],
            },
            "ais": self._ai_roster(rt),
            "clock": {"startedAt": rt.clock_started_at, "durationS": 720},
            "question": self._public_question(rt),
        }
        key = rt.current_key
        if st in (State.QUESTION_OPEN, State.QUESTION_CLOSED) and key:
            # Counts only (never choices): "23 / 41 réponses" and how many AIs have answered.
            view["progress"] = {
                "questionKey": key,
                "count": rt.answer_count[key],
                "eligible": self.eligible_count(rt, key),
                "aiAnswered": len(rt.ai_answered.get(key, set())),
                "aiTotal": self._ai_total(rt),
            }
        if st == State.RESULTS and key and key in rt.results:
            view["results"] = rt.results[key]
        if st in (State.LEADERBOARD, State.PODIUM, State.ENDED) and rt.board:
            rows = rt.board["rows"]
            top = [r for r in rows if r["rank"] <= 8]
            ai_rows = [r for r in rows if r["kind"] == "ai" and r not in top]
            view["leaderboard"] = {"rows": top + ai_rows, "summary": rt.board["summary"]}
        if st in (State.PODIUM, State.ENDED):
            view["podium"] = {"step": rt.podium_step if st == State.PODIUM else PODIUM_STEPS}
            view["discussion"] = rt.pack["discussion"]["final"]
        return view

    def host_view(self, rt: Runtime) -> dict[str, Any]:
        view = self.screen_view(rt)
        view["role"] = "host"
        view["gameUuid"] = rt.id
        key = rt.current_key
        view["host"] = {
            "next": self.natural_next(rt),
            "cue": cues.cue(rt.state, key, rt.podium_step),
            "canLock": rt.state == State.QUESTION_OPEN,
            "canSkip": rt.state in (State.QUESTION_INTRO, State.QUESTION_OPEN, State.QUESTION_CLOSED),
            "skippedSystems": sorted(rt.skipped_systems),
            # Job status only (never the AI's choice) until the reveal: this screen is projected.
            "aiJobs": [{"system": s, "status": rt.ai_status.get((key, s), "—")} for s in SYSTEMS]
            if key and rt.ai_mode != "human_only"
            else [],
            "players": [
                {"id": p.id, "name": p.name, "pseudonym": p.pseudonym, "active": p.active}
                for p in rt.players.values()
                if p.kind == "human"
            ],
            "budget": rt.budget.snapshot() if rt.budget and rt.ai_mode == "live" else None,
        }
        return view

    def player_view(self, rt: Runtime, pid: str, my_answer: Answer | None = None) -> dict[str, Any]:
        p = rt.players.get(pid)
        st = State(rt.state)
        key = rt.current_key
        view: dict[str, Any] = {
            "role": "player",
            "code": rt.code,
            "state": rt.state,
            "revision": rt.revision,
            "serverTime": _now(),
            "me": {"id": pid, "name": p.name if p else "", "active": bool(p and p.active)},
            "question": self._public_question(rt),
            "aiModeLabel": {
                "live": "IA en direct",
                "replay": "Exécution enregistrée",
                "simulation": "Simulation",
                "human_only": "Humains seulement",
            }[rt.ai_mode],
        }
        if p and key and key in rt.questions:
            view["eligible"] = (
                self.eligible(rt, p, key) if rt.questions[key].opened_at else (p.joined_at < _now())
            )
            if my_answer is not None:
                view["myAnswer"] = self._receipt(my_answer, key)
        if st == State.RESULTS and key and p and my_answer is not None:
            qd = rt.qdefs[key]
            view["myResult"] = {
                "correct": my_answer.correct,
                "points": my_answer.points,
                "scored": qd["scored"],
            }
        if st == State.RESULTS and key == "q3c":
            view["roundSummary"] = True
        if st in (State.LEADERBOARD, State.PODIUM, State.ENDED) and rt.board and p:
            row = next((r for r in rt.board["rows"] if r["id"] == pid), None)
            if row:
                view["standing"] = {
                    "rank": row["rank"],
                    "score": row["score"],
                    "of": len(rt.board["rows"]),
                    "gained": row["gained"],
                }
        if st == State.RESULTS and rt.board and p:
            row = next((r for r in rt.board["rows"] if r["id"] == pid), None)
            if row:
                view["standing"] = {"rank": row["rank"], "score": row["score"], "of": len(rt.board["rows"])}
        return view

    async def my_answer(self, rt: Runtime, pid: str) -> Answer | None:
        key = rt.current_key
        if key is None:
            return None
        async with self.db.session() as s:
            return (
                await s.execute(
                    select(Answer).where(Answer.player_id == pid, Answer.question_id == rt.questions[key].id)
                )
            ).scalar_one_or_none()

    async def locked(self, rt: Runtime, fn: Callable[[], T]) -> T:
        """Build a view under the game lock, so state and revision always belong to the same transition.

        Transitions mutate state, await database writes, then bump the revision; a view taken in between
        would pair the new state with the old revision and make the presenter's next action "stale".
        """
        async with rt.lock:
            return fn()

    async def broadcast(self, rt: Runtime) -> None:
        # Personal views (own answer and own result only).
        key = rt.current_key
        mine: dict[str, Answer] = {}
        if key is not None:
            async with self.db.session() as s:
                rows = (
                    (await s.execute(select(Answer).where(Answer.question_id == rt.questions[key].id)))
                    .scalars()
                    .all()
                )
            mine = {a.player_id: a for a in rows}

        def build() -> tuple[dict[str, Any], dict[str, Any], list[tuple[str, dict[str, Any]]]]:
            players = [
                (p.id, self._envelope(rt, {"view": self.player_view(rt, p.id, mine.get(p.id))}))
                for p in list(rt.players.values())
                if p.kind == "human"
            ]
            return (
                self._envelope(rt, {"view": self.screen_view(rt)}),
                self._envelope(rt, {"view": self.host_view(rt)}),
                players,
            )

        screen, host, players = await self.locked(rt, build)
        await self.bc.emit("snapshot", screen, f"screens:{rt.id}")
        await self.bc.emit("snapshot", host, f"host:{rt.id}")
        for pid, env in players:
            await self.bc.emit("snapshot", env, f"player:{pid}")

    async def _emit_participants(self, rt: Runtime) -> None:
        humans = self.humans(rt)
        data = self._envelope(
            rt,
            {
                "count": len(humans),
                "names": [p.name for p in sorted(humans, key=lambda p: p.joined_at)][-60:],
            },
        )
        await self.bc.emit("participant_count", data, f"screens:{rt.id}")
        await self.bc.emit("participant_count", data, f"host:{rt.id}")

    # ------------------------------------------------------------------ readiness
    async def readiness(self) -> dict[str, Any]:
        checks: dict[str, Any] = {}
        checks["database"] = {"ok": await self.db.ping()}
        problem = self.s.public_url_problem()
        checks["publicUrl"] = {"ok": problem is None, "detail": problem or self.s.public_base_url}
        checks["mode"] = {"ok": True, "detail": self.s.ai_mode}
        for system in SYSTEMS:
            if self.s.ai_mode == "human_only":
                checks[system] = {"ok": None, "detail": "mode humains seulement"}
                continue
            if self.s.ai_mode == "simulation":
                checks[system] = {"ok": True, "detail": "Simulation (aucun appel réseau)"}
                continue
            if self.s.ai_mode == "live":
                prob = config_problem(self.s, system)
                if prob:
                    checks[system] = {"ok": False, "detail": prob}
                    continue
            try:
                p = make_provider(self.s, system, self.s.ai_mode, replay_store=self.replay_store)
                checks[system] = await p.readiness()
                checks[system]["model"] = p.model
            except ProviderError as e:
                checks[system] = {"ok": False, "detail": str(e)}
        return checks


def ai_payload(qd: dict[str, Any], key: str, previous: dict[str, Any] | None) -> dict[str, Any]:
    """Explicit allowlist of what a model may see for one phase (same evidence as the class)."""
    payload: dict[str, Any] = {
        "instruction": qd["instruction_en"],
        "examples": [
            {k: v for k, v in ex.items() if k in ("input", "output", "skill")} for ex in qd["examples"]
        ],
        "test_input": qd["test"],
        "output_height": len(qd["test"]),
        "output_width": len(qd["test"][0]),
        "options": [{"letter": o["letter"], "grid": o["grid"]} for o in qd["options"]],
    }
    if key == "q3b":
        payload["new_example_index"] = len(qd["examples"])
        if previous is not None:
            payload["previous_answer"] = previous
    return payload


def _public_error(status: str) -> str | None:
    return {
        "timeout": "Délai dépassé",
        "provider_error": "Erreur du fournisseur",
        "invalid_output": "Réponse invalide",
        "unavailable": "IA indisponible",
        "cancelled": "Annulé",
        "budget_exhausted": "Budget épuisé",
        "interrupted": "Interrompu (redémarrage)",
        "late": "Hors délai",
    }.get(status)


def _public_trace(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Actual tool observations only (operation lists and match counts); no free-form model text."""
    out = []
    for t in trace:
        if t.get("type") == "tool":
            out.append(
                {
                    "tMs": t.get("t_ms"),
                    "program": t.get("program"),
                    "skill": t.get("skill"),
                    "status": t.get("status"),
                    "allMatch": t.get("all_match"),
                    "compatible": t.get("compatible"),
                    "checked": t.get("checked"),
                    "appliedToTest": t.get("applied_to_test"),
                    "error": (t.get("error") or "")[:120] or None,
                }
            )
        elif t.get("type") in ("model_call", "final", "parse_error"):
            out.append(
                {
                    "tMs": t.get("t_ms"),
                    "kind": t.get("type"),
                    "status": t.get("status"),
                    "latencyMs": t.get("latency_ms"),
                }
            )
    return out
