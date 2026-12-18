"""Provider-neutral AI types.

A Provider drives one conversation (`Conversation`) in its own native message
format and returns normalised `ChatResult`s. The rest of the application never
sees provider-specific payloads except as recorded raw JSON.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

SYSTEMS = ("standard", "reasoning", "agent")
SYSTEM_LABELS = {
    "human": "Humains",
    "standard": "Standard LLM",
    "reasoning": "Reasoning LLM",
    "agent": "Augmented Agent",
}
# Final states of a prediction (live AI job or benchmark record).
JOB_STATUSES = (
    "pending",
    "running",
    "answer",  # valid answer
    "uncertain",  # valid insufficient_information response
    "invalid_output",
    "provider_error",
    "timeout",
    "late",  # valid answer that arrived after the scoring window
    "unavailable",  # not configured / replay missing / skipped by the presenter
    "cancelled",
    "budget_exhausted",
    "interrupted",  # app restarted mid-request; never re-sent automatically
)
SOURCE_LABELS = {
    "live": "IA en direct",
    "replay": "Exécution enregistrée",
    "simulation": "Simulation",
    "human": "Humains",
}


class ProviderError(Exception):
    """kind: rate_limit | timeout | http | connection | refusal | config | replay_missing | invalid_response."""

    def __init__(self, kind: str, message: str, status: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.status = status


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: Any  # parsed JSON (may be any type; validated by the tool)
    parse_error: str | None = None


@dataclass
class ChatResult:
    text: str
    tool_calls: list[ToolCall]
    usage: dict[str, int]
    finish_reason: str
    latency_ms: int
    raw: dict[str, Any] = field(default_factory=dict)
    recorded_at: str | None = None  # set when produced by recorded replay

    def normalized(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "tool_calls": [
                {"id": c.id, "name": c.name, "arguments": c.arguments, "parse_error": c.parse_error}
                for c in self.tool_calls
            ],
            "usage": self.usage,
            "finish_reason": self.finish_reason,
        }


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class Conversation:
    """Native message list plus a provider-neutral transcript used for hashing and replay."""

    system: str
    native: list[Any] = field(default_factory=list)
    transcript: list[dict[str, Any]] = field(default_factory=list)

    def add_user(self, text: str) -> None:
        self.transcript.append({"role": "user", "text": text})

    def add_assistant(self, res: ChatResult) -> None:
        self.transcript.append({"role": "assistant", **res.normalized()})

    def add_tool_results(self, results: list[tuple[ToolCall, str, bool]]) -> None:
        self.transcript.append(
            {
                "role": "tool",
                "results": [{"id": c.id, "content": content, "is_error": err} for c, content, err in results],
            }
        )


class Provider(Protocol):
    provider_name: str
    model: str
    source_mode: str  # live | replay | simulation

    def settings(self) -> dict[str, Any]: ...

    def start(self, system: str, user_text: str) -> Conversation: ...

    async def send(self, conv: Conversation, tools: list[ToolSpec] | None, timeout: float) -> ChatResult: ...

    def add_tool_results(self, conv: Conversation, results: list[tuple[ToolCall, str, bool]]) -> None: ...

    def add_user(self, conv: Conversation, text: str) -> None: ...

    async def readiness(self) -> dict[str, Any]: ...


@dataclass
class CallRecord:
    """One provider request, persisted as a ModelCall row."""

    seq: int
    provider: str
    model: str
    source_mode: str
    request_hash: str
    request: dict[str, Any]
    response: dict[str, Any] | None
    status: str
    latency_ms: int
    usage: dict[str, int]


@dataclass
class ToolRecord:
    seq: int
    tool: str
    args: Any
    result: dict[str, Any]
    status: str
    elapsed_ms: int


@dataclass
class Outcome:
    status: str
    response_status: str | None = None  # answer | insufficient_information
    choice: str | None = None
    grid: list[list[int]] | None = None
    confidence: int | None = None
    latency_ms: int = 0
    error: str | None = None
    calls: list[CallRecord] = field(default_factory=list)
    tools: list[ToolRecord] = field(default_factory=list)
    trace: list[dict[str, Any]] = field(default_factory=list)
    recorded_at: str | None = None

    @property
    def model_calls(self) -> int:
        return len(self.calls)

    @property
    def tool_calls(self) -> int:
        return len(self.tools)

    def usage(self) -> dict[str, int]:
        tot: dict[str, int] = {}
        for c in self.calls:
            for k, v in c.usage.items():
                if isinstance(v, int):
                    tot[k] = tot.get(k, 0) + v
        return tot
