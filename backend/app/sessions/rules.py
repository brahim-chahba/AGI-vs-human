"""Pure game rules: states, transitions, scoring, leaderboard. No I/O."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum


class State(StrEnum):
    LOBBY = "LOBBY"
    QUESTION_INTRO = "QUESTION_INTRO"
    QUESTION_OPEN = "QUESTION_OPEN"
    QUESTION_CLOSED = "QUESTION_CLOSED"
    RESULTS = "RESULTS"
    LEADERBOARD = "LEADERBOARD"
    PODIUM = "PODIUM"
    ENDED = "ENDED"


QUESTION_ORDER = ("q1", "q2", "q3a", "q3b", "q3c", "q4")
HIDDEN_UNTIL_TRANSFER = {"q3a", "q3b"}  # no reveal until after q3c
ROUND3 = ("q3a", "q3b", "q3c")
PODIUM_STEPS = 4  # 0: nothing, 1: 3rd, 2: 2nd, 3: 1st, 4: humans vs AI summary

TRANSITIONS: dict[State, set[State]] = {
    State.LOBBY: {State.QUESTION_INTRO, State.ENDED},
    State.QUESTION_INTRO: {State.QUESTION_OPEN, State.QUESTION_INTRO, State.PODIUM, State.ENDED},
    State.QUESTION_OPEN: {State.QUESTION_CLOSED, State.ENDED},
    State.QUESTION_CLOSED: {State.RESULTS, State.QUESTION_INTRO, State.PODIUM, State.ENDED},
    State.RESULTS: {State.LEADERBOARD, State.ENDED},
    State.LEADERBOARD: {State.QUESTION_INTRO, State.PODIUM, State.ENDED},
    State.PODIUM: {State.PODIUM, State.ENDED},
    State.ENDED: set(),
}


class TransitionError(ValueError):
    pass


def check_transition(src: State, dst: State) -> None:
    if dst not in TRANSITIONS[src]:
        raise TransitionError(f"transition {src} -> {dst} is not allowed")


def points_for(correct: bool, elapsed_ms: int, window_s: float, scored: bool) -> int:
    """round(1000 * (1 - 0.5 * t / T)), from 500 to 1000 for a correct timely answer; else 0."""
    if not (correct and scored):
        return 0
    t = min(max(elapsed_ms / 1000.0, 0.0), float(window_s))
    return int(math.floor(1000.0 * (1.0 - 0.5 * t / float(window_s)) + 0.5))


@dataclass(frozen=True)
class ScoreRow:
    player_id: str
    name: str
    kind: str
    system: str | None
    score: int
    total_ms: int
    correct: int


@dataclass(frozen=True)
class AnswerLite:
    player_id: str
    question_key: str
    points: int
    elapsed_ms: int
    correct: bool | None
    late: bool
    scored: bool


def leaderboard(
    players: Sequence[tuple[str, str, str, str | None]],
    answers: Iterable[AnswerLite],
    upto: set[str],
) -> list[ScoreRow]:
    """Totals over the questions in `upto`. Ties broken by lower total time, then name."""
    score: Counter[str] = Counter()
    total_ms: Counter[str] = Counter()
    correct: Counter[str] = Counter()
    for a in answers:
        if a.question_key not in upto or not a.scored or a.late:
            continue
        score[a.player_id] += a.points
        total_ms[a.player_id] += a.elapsed_ms
        correct[a.player_id] += 1 if a.correct else 0
    rows = [
        ScoreRow(pid, name, kind, system, score[pid], total_ms[pid], correct[pid])
        for pid, name, kind, system in players
    ]
    rows.sort(key=lambda r: (-r.score, r.total_ms, r.name.casefold()))
    return rows


def ranks(rows: Sequence[ScoreRow]) -> dict[str, int]:
    """Competition ranking (1, 2, 2, 4) on (score, total time)."""
    out: dict[str, int] = {}
    prev: tuple[int, int] | None = None
    rank = 0
    for i, r in enumerate(rows, start=1):
        key = (r.score, r.total_ms)
        if key != prev:
            rank = i
            prev = key
        out[r.player_id] = rank
    return out


def most_common(choices: Sequence[str]) -> str | None:
    """Most common complete answer; 'tie' when several share the top count; None when empty."""
    if not choices:
        return None
    c = Counter(choices).most_common()
    if len(c) > 1 and c[0][1] == c[1][1]:
        return "tie"
    return c[0][0]
