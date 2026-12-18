"""Run one prediction for one system: direct structured answer, or the bounded verifier loop.

Same retry policy for every system: at most one schema-format retry, with no new
evidence, subject to remaining time and budget. A timeout is never turned into
an uncertainty response.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from .base import CallRecord, ChatResult, Conversation, Outcome, Provider, ProviderError, ToolCall, ToolRecord
from .budget import Budget, BudgetExhausted
from .prompts import RETRY_MESSAGE, ParseError, parse_choice, parse_grid, system_prompt, user_prompt
from .replay import request_key
from .verifier import VERIFY_TOOL, verify_candidate

MIN_REQUEST_SECONDS = 1.0

ERROR_STATUS = {
    "timeout": "timeout",
    "rate_limit": "provider_error",
    "http": "provider_error",
    "connection": "provider_error",
    "refusal": "provider_error",
    "invalid_response": "provider_error",
    "config": "unavailable",
    "replay_missing": "unavailable",
}


class _Stop(Exception):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


class Run:
    def __init__(
        self,
        provider: Provider,
        payload: dict[str, Any],
        fmt: str,
        *,
        time_limit: float,
        model_timeout: float,
        budget: Budget | None,
        max_tool_calls: int = 4,
    ):
        self.p = provider
        self.payload = payload
        self.fmt = fmt
        self.t0 = time.monotonic()
        self.deadline = self.t0 + time_limit
        self.model_timeout = model_timeout
        self.budget = budget
        self.max_tool_calls = max_tool_calls
        self.out = Outcome(status="running")

    def _elapsed_ms(self) -> int:
        return int((time.monotonic() - self.t0) * 1000)

    async def call(self, conv: Conversation, with_tool: bool) -> ChatResult:
        remaining = self.deadline - time.monotonic()
        if remaining < MIN_REQUEST_SECONDS:
            raise _Stop("timeout", "time limit reached before the next request")
        if self.budget is not None and self.p.source_mode == "live":
            try:
                self.budget.reserve(self.p.model)
            except BudgetExhausted as e:
                raise _Stop("budget_exhausted", str(e)) from e
        tools = [VERIFY_TOOL] if with_tool else None
        key = request_key(self.p.provider_name, self.p.model, self.p.settings(), conv, tools)
        req = {
            "transcript_tail": conv.transcript[-1:],
            "tools": [t.name for t in tools or []],
            "settings": self.p.settings(),
        }
        seq = len(self.out.calls) + 1
        try:
            res = await self.p.send(conv, tools, min(self.model_timeout, remaining))
        except asyncio.CancelledError:
            # Cancelled mid-request (presenter moved on): the request was sent and may be billed.
            if self.budget is not None and self.p.source_mode == "live":
                self.budget.commit(self.p.model, None)
            raise
        except ProviderError as e:
            if self.budget is not None and self.p.source_mode == "live":
                self.budget.commit(self.p.model, None)
            self.out.calls.append(
                CallRecord(
                    seq, self.p.provider_name, self.p.model, self.p.source_mode, key, req, None, e.kind, 0, {}
                )
            )
            self.out.trace.append(
                {"t_ms": self._elapsed_ms(), "type": "model_call", "status": e.kind, "error": str(e)}
            )
            raise _Stop(ERROR_STATUS.get(e.kind, "provider_error"), str(e)) from e
        if self.budget is not None and self.p.source_mode == "live":
            self.budget.commit(self.p.model, res.usage)
        if res.recorded_at:
            self.out.recorded_at = res.recorded_at
        self.out.calls.append(
            CallRecord(
                seq,
                self.p.provider_name,
                self.p.model,
                self.p.source_mode,
                key,
                req,
                {"normalized": res.normalized(), "raw": res.raw},
                "ok",
                res.latency_ms,
                res.usage,
            )
        )
        self.out.trace.append(
            {
                "t_ms": self._elapsed_ms(),
                "type": "model_call",
                "status": "ok",
                "latency_ms": res.latency_ms,
                "tool_calls": len(res.tool_calls),
                "finish_reason": res.finish_reason,
            }
        )
        return res

    def parse(self, res: ChatResult) -> None:
        if self.fmt == "choice":
            rs, letter, conf = parse_choice(res.text, self.payload["options"])
            self.out.choice = letter
        else:
            rs, grid, conf = parse_grid(res.text, self.payload["output_height"], self.payload["output_width"])
            self.out.grid = grid
        self.out.response_status = rs
        self.out.confidence = conf
        self.out.status = "uncertain" if rs == "insufficient_information" else "answer"

    async def finish_text(self, conv: Conversation, res: ChatResult, retried: bool, with_tool: bool) -> bool:
        """Try to parse; return False if a format retry should happen."""
        try:
            self.parse(res)
            self.out.trace.append({"t_ms": self._elapsed_ms(), "type": "final", "status": self.out.status})
            return True
        except ParseError as e:
            partial = " (partial completion)" if res.finish_reason in ("length", "max_tokens") else ""
            self.out.trace.append(
                {"t_ms": self._elapsed_ms(), "type": "parse_error", "error": f"{e}{partial}"}
            )
            if retried:
                raise _Stop("invalid_output", f"{e}{partial}") from e
            return False

    async def direct(self) -> None:
        conv = self.p.start(system_prompt(self.fmt, False, 0), user_prompt(self.payload, self.fmt))
        res = await self.call(conv, False)
        if await self.finish_text(conv, res, False, False):
            return
        self.p.add_user(conv, RETRY_MESSAGE)
        res = await self.call(conv, False)
        await self.finish_text(conv, res, True, False)

    async def agent(self) -> None:
        conv = self.p.start(
            system_prompt(self.fmt, True, self.max_tool_calls), user_prompt(self.payload, self.fmt)
        )
        retried = False
        executed = 0
        for _turn in range(self.max_tool_calls + 3):
            res = await self.call(conv, True)
            if res.tool_calls:
                results: list[tuple[ToolCall, str, bool]] = []
                for c in res.tool_calls:
                    t0 = time.monotonic()
                    if c.name != VERIFY_TOOL.name:
                        obs = {"status": "rejected", "error": f"unknown tool {c.name[:40]!r}"}
                    elif c.parse_error:
                        obs = {"status": "rejected", "error": c.parse_error}
                    elif executed >= self.max_tool_calls:
                        obs = {
                            "status": "rejected",
                            "error": "tool call limit reached: give your final answer now",
                        }
                    else:
                        obs = verify_candidate(self._public_for_tool(), c.arguments)
                        executed += 1
                    status = obs.get("status", "ok")
                    el = int((time.monotonic() - t0) * 1000)
                    self.out.tools.append(
                        ToolRecord(len(self.out.tools) + 1, c.name, c.arguments, obs, status, el)
                    )
                    self.out.trace.append(
                        {
                            "t_ms": self._elapsed_ms(),
                            "type": "tool",
                            "tool": c.name,
                            "program": c.arguments.get("program") if isinstance(c.arguments, dict) else None,
                            "skill": c.arguments.get("skill") if isinstance(c.arguments, dict) else None,
                            "status": status,
                            "all_match": obs.get("all_match"),
                            "compatible": obs.get("compatible_examples"),
                            "checked": obs.get("examples_checked"),
                            "applied_to_test": "test_prediction" in obs,
                            "error": obs.get("error"),
                        }
                    )
                    results.append((c, json.dumps(obs, separators=(",", ":")), status != "ok"))
                self.p.add_tool_results(conv, results)
                continue
            if await self.finish_text(conv, res, retried, True):
                return
            retried = True
            self.p.add_user(conv, RETRY_MESSAGE)
        raise _Stop("invalid_output", "exhausted the turn limit without a final answer")

    def _public_for_tool(self) -> dict[str, Any]:
        # The verifier only ever receives the public examples and the public test input.
        return {"examples": self.payload["examples"], "test_input": self.payload["test_input"]}

    async def run(self, system: str) -> Outcome:
        try:
            if system == "agent":
                await self.agent()
            else:
                await self.direct()
        except _Stop as s:
            self.out.status = s.status
            self.out.error = str(s)
        self.out.latency_ms = self._elapsed_ms()
        return self.out


async def predict(
    provider: Provider,
    system: str,
    payload: dict[str, Any],
    fmt: str,
    *,
    time_limit: float,
    model_timeout: float,
    budget: Budget | None,
    max_tool_calls: int = 4,
) -> Outcome:
    run = Run(
        provider,
        payload,
        fmt,
        time_limit=time_limit,
        model_timeout=model_timeout,
        budget=budget,
        max_tool_calls=max_tool_calls,
    )
    return await run.run(system)
