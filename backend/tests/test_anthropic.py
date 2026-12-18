"""Anthropic adapter through the official `anthropic` SDK, over real HTTP, against a local fake
Messages API (tools/fake_provider). No request reaches Anthropic and nothing is billed.

What this proves: request construction (model, max_tokens, system, adaptive thinking, effort,
tools), tool_use → tool_result turns, thinking blocks passed back unchanged, usage accounting,
refusal and 429 handling, the free readiness probe, and a full live game with the agent on
the Anthropic adapter. What it cannot prove: behaviour of the real API and real models.
"""

import json

from conftest import Host

from app.ai.providers.anthropic_provider import AnthropicProvider
from app.ai.runner import predict
from app.engine.packs import build_rehearsal_pack
from app.sessions.service import ai_payload

PACK = build_rehearsal_pack()
Q = {q["key"]: q for q in PACK["questions"]}


def root(fake_provider: str) -> str:
    return fake_provider.removesuffix("/v1")  # the SDK appends /v1/messages itself


def anthropic(fake_provider: str, model: str, **kw) -> AnthropicProvider:
    return AnthropicProvider("test-key", model, base_url=root(fake_provider), max_output_tokens=1024, **kw)


async def run(p, key, system="standard"):
    return await predict(
        p, system, ai_payload(Q[key], key, None), "choice", time_limit=20.0, model_timeout=8.0, budget=None
    )


def log_lines(path):
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


async def test_standard_answer_via_sdk(fake_provider, tmp_path, monkeypatch):
    log = tmp_path / "anthropic.jsonl"
    monkeypatch.setenv("FAKE_LOG", str(log))
    out = await run(anthropic(fake_provider, "fake-solver"), "q1")
    assert out.status == "answer" and out.choice == Q["q1"]["correct"]
    assert out.model_calls == 1 and out.calls[0].usage == {"input_tokens": 120, "output_tokens": 30}
    req = log_lines(log)[0]
    assert req["anthropic"] and req["model"] == "fake-solver" and req["max_tokens"] == 1024
    assert "thinking" not in req and "tools" not in req
    for private in ('"correct"', '"rule"', '"program"', '"steps"'):
        assert private not in json.dumps(req["messages"])


async def test_agent_tool_loop_with_adaptive_thinking(fake_provider, tmp_path, monkeypatch):
    log = tmp_path / "anthropic.jsonl"
    monkeypatch.setenv("FAKE_LOG", str(log))
    p = anthropic(fake_provider, "fake-agent", thinking=True, effort="medium")
    out = await run(p, "q4", system="agent")
    assert out.status == "answer" and out.choice == Q["q4"]["correct"]
    assert out.tool_calls == 1 and out.tools[0].result["all_match"] is True
    first, second = log_lines(log)
    assert first["thinking"] == {"type": "adaptive"} and first["output_config"] == {"effort": "medium"}
    assert first["tools"][0]["name"] == "verify_candidate" and "input_schema" in first["tools"][0]
    # The fake API rejects a follow-up whose thinking block was dropped or altered: reaching a
    # second request that succeeded proves the block went back unchanged, with its tool_result.
    assistant = second["messages"][1]
    assert any(b["type"] == "thinking" and b["signature"] for b in assistant["content"])
    tool_result = second["messages"][2]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["tool_use_id"] == "toolu_fake1"
    # Persisted call records (request and response) never contain the thinking text.
    stored = json.dumps([{"request": c.request, "response": c.response} for c in out.calls], default=str)
    assert "PRIVATE-THINKING-MARKER" not in stored
    assert '"omitted": true' in stored


async def test_refusal_is_a_provider_error_not_a_substitute(fake_provider):
    out = await run(anthropic(fake_provider, "fake-refusal"), "q1")
    assert out.status == "provider_error" and out.choice is None
    assert "refusal" in (out.error or "")


async def test_rate_limit_is_reported(fake_provider):
    out = await run(anthropic(fake_provider, "fake-429"), "q1")
    assert out.status == "provider_error" and "429" in (out.error or "")


async def test_readiness_probe_is_free(fake_provider, tmp_path, monkeypatch):
    log = tmp_path / "anthropic.jsonl"
    monkeypatch.setenv("FAKE_LOG", str(log))
    assert (await anthropic(fake_provider, "fake-solver").readiness())["ok"] is True
    missing = await anthropic(fake_provider, "no-such-model").readiness()
    assert missing["ok"] is False and "introuvable" in missing["detail"]
    assert not log.exists()  # GET /v1/models/{id} only: no message was created


def test_live_game_with_agent_on_anthropic_adapter(app_factory, fake_provider):
    app = app_factory(
        ai_mode="live",
        standard_base_url=fake_provider,
        standard_model="fake-solver",
        reasoning_provider="anthropic",
        reasoning_base_url=root(fake_provider),
        reasoning_api_key="test-key",
        reasoning_model="fake-agent",
        reasoning_effort="medium",
    )
    host = Host(app)
    checks = host.c.get("/api/host/readiness").json()["checks"]
    assert checks["agent"]["ok"] is True and checks["reasoning"]["ok"] is True
    host.create(mode="live")
    host.act("start")
    host.open_question()
    host.wait_ai("q1")
    host.act("lock")
    res = host.wait_state("RESULTS")["results"]
    by = {a["system"]: a for a in res["ais"]}
    assert by["agent"]["status"] == "answer" and by["agent"]["choice"] == res["correct"]
    assert by["agent"]["toolCalls"] == 1
    assert by["reasoning"]["status"] in ("answer", "uncertain")
    assert all(a["sourceLabel"] == "IA en direct" for a in res["ais"])
