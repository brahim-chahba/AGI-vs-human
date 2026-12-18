"""Deterministic test double ("Simulation").

For development, walkthroughs and tests only. It never looks at hidden answers
(it receives exactly the same public prompt as a real model) and picks
pseudo-randomly from a hash of that prompt. Every output it produces is labelled
« Simulation » and excluded from scientific results and verified leaderboards.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from typing import Any

from ..base import ChatResult, Conversation, ToolCall, ToolSpec

LATENCY_RANGE_MS = {"standard": (2000, 6000), "reasoning": (6000, 15000), "agent": (3000, 7000)}
CANDIDATE_PROGRAMS = [
    ["rotate_cw"],
    ["mirror_lr"],
    ["rotate_cw", "swap_1_2"],
    ["keep_largest", "mirror_lr", "swap_1_2"],
    ["keep_smallest"],
    ["keep_1"],
    ["swap_1_2"],
    ["rotate_180"],
]


class SimulatedProvider:
    provider_name = "simulation"
    source_mode = "simulation"

    def __init__(self, role: str, speed: float = 1.0, seed: str = "sim"):
        self.role = role
        self.model = f"simulation-{role}"
        self.speed = speed
        self.seed = seed

    def settings(self) -> dict[str, Any]:
        return {"double": "deterministic hash policy", "role": self.role}

    def start(self, system: str, user_text: str) -> Conversation:
        conv = Conversation(system=system)
        conv.transcript.append({"role": "system", "text": system})
        conv.add_user(user_text)
        return conv

    def add_user(self, conv: Conversation, text: str) -> None:
        conv.add_user(text)

    def add_tool_results(self, conv: Conversation, results: list[tuple[ToolCall, str, bool]]) -> None:
        conv.add_tool_results(results)

    def _h(self, *parts: str) -> int:
        return int(hashlib.sha256("|".join((self.seed, self.role, *parts)).encode()).hexdigest()[:12], 16)

    async def send(self, conv: Conversation, tools: list[ToolSpec] | None, timeout: float) -> ChatResult:
        user = next(m["text"] for m in conv.transcript if m["role"] == "user")
        turns = sum(1 for m in conv.transcript if m["role"] == "assistant")
        lo, hi = LATENCY_RANGE_MS[self.role]
        latency = lo + self._h(user, str(turns)) % (hi - lo)
        t0 = time.perf_counter()
        if self.speed > 0:
            await asyncio.sleep(min(latency / 1000.0 * self.speed, timeout))
        calls: list[ToolCall] = []
        text = ""
        if tools and turns == 0:
            prog = CANDIDATE_PROGRAMS[self._h(user, "prog") % len(CANDIDATE_PROGRAMS)]
            calls = [
                ToolCall(
                    id=f"sim-{turns}",
                    name="verify_candidate",
                    arguments={"program": prog, "apply_to_test": True},
                )
            ]
        else:
            text = self._answer(user)
        res = ChatResult(
            text=text,
            tool_calls=calls,
            usage={"input_tokens": 0, "output_tokens": 0},
            finish_reason="tool_calls" if calls else "stop",
            latency_ms=int((time.perf_counter() - t0) * 1000),  # measured, never the nominal value
            raw={"simulation": True},
        )
        conv.add_assistant(res)
        return res

    def _answer(self, user: str) -> str:
        conf = 40 + self._h(user, "conf") % 56
        letters = re.findall(r"^([A-D]): ", user, re.M)
        if letters:
            return json.dumps({"choice": letters[self._h(user, "choice") % len(letters)], "confidence": conf})
        m = re.search(r"Test input \((\d+)x(\d+)\): (\[\[.*?\]\])", user)
        if not m:
            return "{}"
        grid = json.loads(m.group(3))
        k = self._h(user, "grid") % 3
        if k == 0:
            grid = [list(r) for r in zip(*grid[::-1], strict=False)]  # quarter turn clockwise
        elif k == 1:
            grid = [list(reversed(r)) for r in grid]
        return json.dumps({"status": "answer", "grid": grid, "confidence": conf})

    async def readiness(self) -> dict[str, Any]:
        return {"ok": True, "detail": "Simulation (aucun appel réseau)"}
