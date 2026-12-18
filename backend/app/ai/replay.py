"""Recorded replay: genuine saved API responses, keyed by the exact request.

The key hashes provider, model, settings, tool names and the provider-neutral
transcript (system prompt, user prompts with the public task, earlier model
outputs and tool observations). A different task, prompt, phase, model or
configuration therefore never matches. A missing key yields « unavailable »,
never another puzzle's answer.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from ..engine.grid import sha256
from .base import ChatResult, Conversation, ProviderError, ToolCall, ToolSpec


def request_key(
    provider: str, model: str, settings: dict[str, Any], conv: Conversation, tools: list[ToolSpec] | None
) -> str:
    return sha256(
        {
            "provider": provider,
            "model": model,
            "settings": settings,
            "tools": [t.name for t in tools or []],
            "transcript": conv.transcript,
        }
    )


class ReplayStore:
    """JSONL files in a directory: one line per recorded provider call."""

    def __init__(self, directory: str | Path):
        self.dir = Path(directory)
        self._index: dict[str, dict[str, Any]] = {}
        self._stamp: tuple[tuple[str, float], ...] = ()

    def _refresh(self) -> None:
        files = sorted(self.dir.glob("*.jsonl")) if self.dir.exists() else []
        stamp = tuple((str(f), f.stat().st_mtime) for f in files)
        if stamp == self._stamp:
            return
        idx: dict[str, dict[str, Any]] = {}
        for f in files:
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rec = json.loads(line)
                    idx[rec["key"]] = rec
        self._index = idx
        self._stamp = stamp

    def get(self, key: str) -> dict[str, Any] | None:
        self._refresh()
        return self._index.get(key)

    def __len__(self) -> int:
        self._refresh()
        return len(self._index)

    def append(self, filename: str, record: dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        with (self.dir / filename).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")


class RecordingProvider:
    """Wraps a live provider and appends every successful response to a replay file."""

    def __init__(self, inner: Any, store: ReplayStore, filename: str):
        self.inner = inner
        self.store = store
        self.filename = filename
        self.provider_name = inner.provider_name
        self.model = inner.model
        self.source_mode = inner.source_mode

    def settings(self) -> dict[str, Any]:
        return self.inner.settings()

    def start(self, system: str, user_text: str) -> Conversation:
        return self.inner.start(system, user_text)

    def add_user(self, conv: Conversation, text: str) -> None:
        self.inner.add_user(conv, text)

    def add_tool_results(self, conv: Conversation, results: list[tuple[ToolCall, str, bool]]) -> None:
        self.inner.add_tool_results(conv, results)

    async def send(self, conv: Conversation, tools: list[ToolSpec] | None, timeout: float) -> ChatResult:
        key = request_key(self.provider_name, self.model, self.settings(), conv, tools)
        res: ChatResult = await self.inner.send(conv, tools, timeout)
        self.store.append(
            self.filename,
            {
                "key": key,
                "provider": self.provider_name,
                "model": self.model,
                "settings": self.settings(),
                "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "latency_ms": res.latency_ms,
                "response": res.normalized(),
            },
        )
        return res

    async def readiness(self) -> dict[str, Any]:
        return await self.inner.readiness()


class ReplayProvider:
    """Serves recorded responses for an identical request; plays back at the recorded latency."""

    source_mode = "replay"

    def __init__(
        self, store: ReplayStore, provider_name: str, model: str, settings: dict[str, Any], speed: float = 1.0
    ):
        self.store = store
        self.provider_name = provider_name
        self.model = model
        self._settings = settings
        self.speed = speed

    def settings(self) -> dict[str, Any]:
        return self._settings

    def start(self, system: str, user_text: str) -> Conversation:
        conv = Conversation(system=system)
        conv.transcript.append({"role": "system", "text": system})
        conv.add_user(user_text)
        return conv

    def add_user(self, conv: Conversation, text: str) -> None:
        conv.add_user(text)

    def add_tool_results(self, conv: Conversation, results: list[tuple[ToolCall, str, bool]]) -> None:
        conv.add_tool_results(results)

    async def send(self, conv: Conversation, tools: list[ToolSpec] | None, timeout: float) -> ChatResult:
        key = request_key(self.provider_name, self.model, self._settings, conv, tools)
        rec = self.store.get(key)
        if rec is None:
            raise ProviderError(
                "replay_missing", "no recorded response for this exact request (incompatible replay hash)"
            )
        latency = int(rec.get("latency_ms", 0))
        if latency / 1000.0 > timeout:
            await asyncio.sleep(timeout * self.speed)
            raise ProviderError("timeout", "recorded response exceeded the time limit")
        if self.speed > 0:
            await asyncio.sleep(latency / 1000.0 * self.speed)
        r = rec["response"]
        res = ChatResult(
            text=r.get("text", ""),
            tool_calls=[
                ToolCall(c["id"], c["name"], c["arguments"], c.get("parse_error"))
                for c in r.get("tool_calls", [])
            ],
            usage=r.get("usage", {}),
            finish_reason=r.get("finish_reason", ""),
            latency_ms=latency,
            raw={"replay_key": key},
            recorded_at=rec.get("recorded_at"),
        )
        conv.add_assistant(res)
        return res

    async def readiness(self) -> dict[str, Any]:
        n = len(self.store)
        if n == 0:
            return {"ok": False, "detail": "aucun enregistrement dans le dossier de replay"}
        return {
            "ok": True,
            "detail": f"{n} réponses enregistrées disponibles (correspondance exacte requise)",
        }
