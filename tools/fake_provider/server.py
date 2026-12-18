"""Controlled OpenAI-compatible test server (no paid requests).

Behaviour is selected by the requested model name:
  fake-solver     solves from the public prompt by enumerating the operation registry
  fake-agent      calls verify_candidate first, then answers with the verified program's output
  fake-wrong      always picks an incorrect-looking option / unchanged grid
  fake-invalid    returns text that is not JSON (then valid JSON on the format retry)
  fake-garbage    never returns valid JSON (exercises invalid_output)
  fake-429        HTTP 429
  fake-500        HTTP 500
  fake-slow       sleeps FAKE_SLOW_SECONDS (default 30) before answering
  fake-partial    finish_reason=length with a truncated JSON object
  fake-badtool    calls a tool with malicious / unknown arguments, then answers
Every request is appended to FAKE_LOG (JSONL) so tests can inspect prompts for leaks.

It also serves a minimal Anthropic Messages API (POST /v1/messages, GET /v1/models/{id}) in the
real wire format, for the official `anthropic` SDK: fake-solver, fake-agent (tool_use, then
answer), fake-refusal (stop_reason=refusal), fake-429. With `thinking` enabled it returns a
signed thinking block and rejects (HTTP 400) a follow-up whose assistant turn dropped or
altered it, as the real API does for tool use with thinking.

Run: python -m tools.fake_provider.server --port 9911   (from the showcase/ directory)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

from app.engine.candidates import Family, analyse  # noqa: E402
from app.engine.grid import to_grid  # noqa: E402

app = FastAPI()
MODELS = [
    "fake-solver",
    "fake-agent",
    "fake-wrong",
    "fake-invalid",
    "fake-garbage",
    "fake-429",
    "fake-500",
    "fake-slow",
    "fake-partial",
    "fake-badtool",
]


def _log(body: dict[str, Any]) -> None:
    log = os.environ.get("FAKE_LOG", "")
    if log:
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(body) + "\n")


def _parse_task(text: str) -> dict[str, Any]:
    inputs = re.findall(r"^input = (\[\[.*\]\])$", text, re.M)
    outputs = re.findall(r"^output = (\[\[.*\]\])$", text, re.M)
    test = re.search(r"^Test input \((\d+)x(\d+)\): (\[\[.*\]\])$", text, re.M)
    opts = re.findall(r"^([A-D]): (.*)$", text, re.M)
    return {
        "examples": [
            (to_grid(json.loads(i)), to_grid(json.loads(o))) for i, o in zip(inputs, outputs, strict=False)
        ],
        "test": to_grid(json.loads(test.group(3))) if test else None,
        "options": [
            (letter, None if v.strip() == "insufficient_information" else json.loads(v)) for letter, v in opts
        ],
    }


def _solve(task: dict[str, Any]) -> tuple[list[list[int]] | None, int]:
    a = analyse(task["examples"], [task["test"]], Family("fake", depth=3))
    preds = list(a.predictions[0].keys())
    if len(preds) == 1:
        return [list(r) for r in preds[0]], 90
    return None, 50  # ambiguous or unsolved


def _answer_text(task: dict[str, Any], wrong: bool = False) -> str:
    grid, conf = _solve(task)
    if task["options"]:
        letters = [letter for letter, _ in task["options"]]
        if wrong:
            match = [letter for letter, g in task["options"] if g is not None and g != grid]
            return json.dumps({"choice": match[0] if match else letters[0], "confidence": 60})
        if grid is None:
            insuff = [letter for letter, g in task["options"] if g is None]
            return json.dumps({"choice": insuff[0] if insuff else letters[0], "confidence": conf})
        match = [letter for letter, g in task["options"] if g == grid]
        return json.dumps({"choice": match[0] if match else letters[0], "confidence": conf})
    if wrong or grid is None:
        if grid is None and not wrong:
            return json.dumps({"status": "insufficient_information", "grid": None, "confidence": conf})
        return json.dumps({"status": "answer", "grid": [list(r) for r in task["test"]], "confidence": 40})
    return json.dumps({"status": "answer", "grid": grid, "confidence": conf})


def _completion(
    content: str | None, tool_calls: list[dict[str, Any]] | None = None, finish: str = "stop"
) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
        finish = "tool_calls"
    return {
        "id": "fake",
        "object": "chat.completion",
        "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    }


@app.get("/v1/models")
async def models() -> dict[str, Any]:
    return {"data": [{"id": m, "object": "model"} for m in MODELS]}


@app.post("/v1/chat/completions")
async def chat(request: Request) -> JSONResponse:
    body = await request.json()
    _log(body)
    model = body.get("model", "")
    msgs = body.get("messages", [])
    user = next((m["content"] for m in msgs if m["role"] == "user"), "")
    task = _parse_task(user)
    last = msgs[-1]
    if model == "fake-429":
        return JSONResponse({"error": {"message": "rate limited"}}, status_code=429)
    if model == "fake-500":
        return JSONResponse({"error": {"message": "boom"}}, status_code=500)
    if model == "fake-slow":
        await asyncio.sleep(float(os.environ.get("FAKE_SLOW_SECONDS", "30")))
    if model == "fake-partial":
        return JSONResponse(_completion('{"choice": "A", "confid', finish="length"))
    if model == "fake-garbage":
        return JSONResponse(_completion("I think the answer is probably A."))
    if model == "fake-invalid":
        if last["role"] == "user" and "did not match the required JSON format" in str(last.get("content")):
            return JSONResponse(_completion(_answer_text(task)))
        return JSONResponse(_completion("The answer: A"))
    if model == "fake-wrong":
        return JSONResponse(_completion(_answer_text(task, wrong=True)))
    if model in ("fake-solver", "fake-agent", "fake-badtool") and body.get("tools"):
        tool_msgs = [m for m in msgs if m["role"] == "tool"]
        if not tool_msgs:
            if model == "fake-badtool":
                calls = [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": "verify_candidate",
                            "arguments": json.dumps({"program": ["__import__('os').system('id')"]}),
                        },
                    },
                    {
                        "id": "c2",
                        "type": "function",
                        "function": {"name": "run_shell", "arguments": json.dumps({"cmd": "ls"})},
                    },
                    {
                        "id": "c3",
                        "type": "function",
                        "function": {
                            "name": "verify_candidate",
                            "arguments": json.dumps({"program": ["rotate_cw"] * 50}),
                        },
                    },
                    {
                        "id": "c4",
                        "type": "function",
                        "function": {"name": "verify_candidate", "arguments": "{not json"},
                    },
                ]
                return JSONResponse(_completion(None, calls))
            a = analyse(task["examples"], [task["test"]], Family("fake", depth=3))
            prog = list(a.survivors[0]) if a.survivors else ["rotate_cw"]
            prog_json = [p if isinstance(p, str) else p.to_json() for p in prog]
            call = {
                "id": "c1",
                "type": "function",
                "function": {
                    "name": "verify_candidate",
                    "arguments": json.dumps({"program": prog_json, "apply_to_test": True}),
                },
            }
            return JSONResponse(_completion(None, [call]))
        return JSONResponse(_completion(_answer_text(task)))
    return JSONResponse(_completion(_answer_text(task)))


# ---------------------------------------------------------------- Anthropic Messages API (fake)

ANTHROPIC_MODELS = ["fake-solver", "fake-agent", "fake-refusal", "fake-429"]
SIGNATURE = "fake-signature-v1"
THINKING_MARKER = "PRIVATE-THINKING-MARKER"  # must never be persisted by the application


def _anthropic_error(status: int, kind: str, message: str) -> JSONResponse:
    return JSONResponse({"type": "error", "error": {"type": kind, "message": message}}, status_code=status)


def _message(model: str, content: list[dict[str, Any]], stop: str) -> dict[str, Any]:
    return {
        "id": "msg_fake",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": 120, "output_tokens": 30},
    }


@app.get("/v1/models/{model_id}")
async def anthropic_model(model_id: str) -> JSONResponse:
    if model_id not in ANTHROPIC_MODELS:
        return _anthropic_error(404, "not_found_error", f"model: {model_id}")
    return JSONResponse(
        {"type": "model", "id": model_id, "display_name": model_id, "created_at": "2026-01-01T00:00:00Z"}
    )


@app.post("/v1/messages")
async def anthropic_messages(request: Request) -> JSONResponse:
    body = await request.json()
    _log({"anthropic": True, **body})
    has_key = request.headers.get("x-api-key") or request.headers.get("authorization", "").startswith(
        "Bearer "
    )
    if not has_key or not request.headers.get("anthropic-version"):
        return _anthropic_error(401, "authentication_error", "missing credentials or anthropic-version")
    model = body.get("model", "")
    msgs = body.get("messages", [])
    if model not in ANTHROPIC_MODELS:
        return _anthropic_error(404, "not_found_error", f"model: {model}")
    if not isinstance(body.get("max_tokens"), int) or not msgs or msgs[0].get("role") != "user":
        return _anthropic_error(
            400, "invalid_request_error", "max_tokens and a leading user message are required"
        )
    thinking = (body.get("thinking") or {}).get("type") == "adaptive"
    for m in msgs:
        if m["role"] == "assistant" and thinking:
            blocks = m["content"] if isinstance(m["content"], list) else []
            if not any(
                b.get("type") == "thinking"
                and b.get("signature") == SIGNATURE
                and b.get("thinking") == THINKING_MARKER
                for b in blocks
            ):
                return _anthropic_error(400, "invalid_request_error", "thinking block missing or modified")
    if model == "fake-429":
        return _anthropic_error(429, "rate_limit_error", "rate limited")
    user = msgs[0]["content"] if isinstance(msgs[0]["content"], str) else ""
    task = _parse_task(user)
    content: list[dict[str, Any]] = []
    if thinking:
        content.append({"type": "thinking", "thinking": THINKING_MARKER, "signature": SIGNATURE})
    if model == "fake-refusal":
        return JSONResponse(_message(model, content, "refusal"))
    tool_results = [
        b
        for m in msgs
        if m["role"] == "user" and isinstance(m["content"], list)
        for b in m["content"]
        if b.get("type") == "tool_result"
    ]
    if model == "fake-agent" and body.get("tools") and not tool_results:
        a = analyse(task["examples"], [task["test"]], Family("fake", depth=3))
        prog = list(a.survivors[0]) if a.survivors else ["rotate_cw"]
        prog_json = [p if isinstance(p, str) else p.to_json() for p in prog]
        content.append(
            {
                "type": "tool_use",
                "id": "toolu_fake1",
                "name": "verify_candidate",
                "input": {"program": prog_json, "apply_to_test": True},
            }
        )
        return JSONResponse(_message(model, content, "tool_use"))
    content.append({"type": "text", "text": _answer_text(task)})
    return JSONResponse(_message(model, content, "end_turn"))


def main() -> None:
    import uvicorn

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9911)
    args = ap.parse_args()
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
