"""AI orchestration against a controlled OpenAI-compatible server over real HTTP (no paid calls)."""

import asyncio
import json

import pytest
from conftest import make_settings

from app.ai.base import Conversation, ToolSpec
from app.ai.budget import Budget
from app.ai.factory import config_problem, make_provider
from app.ai.prompts import parse_choice, parse_grid
from app.ai.providers.openai_compat import OpenAICompatProvider
from app.ai.replay import RecordingProvider, ReplayProvider, ReplayStore, request_key
from app.ai.runner import predict
from app.ai.verifier import verify_candidate
from app.engine.packs import build_rehearsal_pack
from app.sessions.service import ai_payload

PACK = build_rehearsal_pack()
Q = {q["key"]: q for q in PACK["questions"]}


def payload(key: str, previous=None):
    return ai_payload(Q[key], key, previous)


def provider(base: str, model: str) -> OpenAICompatProvider:
    return OpenAICompatProvider(base, "", model, temperature=0.0, reasoning_effort="", max_output_tokens=512)


async def run(base, model, key="q1", system="standard", budget=None, time_limit=20.0, model_timeout=8.0):
    return await predict(
        provider(base, model),
        system,
        payload(key),
        "choice",
        time_limit=time_limit,
        model_timeout=model_timeout,
        budget=budget,
    )


async def test_solver_answers_correctly(fake_provider):
    out = await run(fake_provider, "fake-solver", "q1")
    assert out.status == "answer" and out.choice == Q["q1"]["correct"]
    assert out.model_calls == 1 and out.calls[0].usage["input_tokens"] == 100


async def test_q3a_ambiguity_is_recognised_by_exhaustive_solver(fake_provider):
    out = await run(fake_provider, "fake-solver", "q3a")
    insuff = next(o["letter"] for o in Q["q3a"]["options"] if o["kind"] == "insufficient_information")
    assert out.choice == insuff and out.status == "uncertain"


async def test_agent_uses_verifier_on_public_examples_only(fake_provider):
    out = await run(fake_provider, "fake-agent", "q4", system="agent")
    assert out.status == "answer" and out.choice == Q["q4"]["correct"]
    assert out.tool_calls == 1 and out.tools[0].tool == "verify_candidate"
    res = out.tools[0].result
    assert res["all_match"] is True and res["examples_checked"] == len(Q["q4"]["examples"])
    assert "test_prediction" in res  # applied to the public test input; never compared with a hidden target
    assert "expected" not in json.dumps(res)


async def test_format_retry_then_success(fake_provider):
    out = await run(fake_provider, "fake-invalid", "q1")
    assert out.status == "answer" and out.model_calls == 2


async def test_invalid_output_after_one_retry(fake_provider):
    out = await run(fake_provider, "fake-garbage", "q1")
    assert out.status == "invalid_output" and out.model_calls == 2


async def test_partial_output(fake_provider):
    out = await run(fake_provider, "fake-partial", "q1")
    assert out.status == "invalid_output"


@pytest.mark.parametrize("model", ["fake-429", "fake-500"])
async def test_provider_errors(fake_provider, model):
    out = await run(fake_provider, model, "q1")
    assert out.status == "provider_error" and out.choice is None
    if model == "fake-500":
        assert out.error == "provider HTTP 500 : boom"  # the provider's own message, for the host log


async def test_timeout(fake_provider, monkeypatch):
    monkeypatch.setenv("FAKE_SLOW_SECONDS", "5")
    out = await run(fake_provider, "fake-slow", "q1", model_timeout=1.0, time_limit=3.0)
    assert out.status == "timeout"


async def test_cancellation_propagates(fake_provider, monkeypatch):
    monkeypatch.setenv("FAKE_SLOW_SECONDS", "5")
    task = asyncio.create_task(run(fake_provider, "fake-slow", "q1"))
    await asyncio.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_adversarial_tool_calls_are_rejected(fake_provider):
    out = await run(fake_provider, "fake-badtool", "q4", system="agent")
    statuses = [t.status for t in out.tools]
    assert all(s != "ok" for s in statuses), statuses
    assert out.tool_calls <= 4
    assert out.status in ("answer", "uncertain")  # model recovers and answers normally


async def test_budget_exhaustion_blocks_calls(fake_provider):
    b = Budget(max_requests=1, max_cost=None, price_table=None)
    first = await run(fake_provider, "fake-solver", "q1", budget=b)
    second = await run(fake_provider, "fake-solver", "q2", budget=b)
    assert first.status == "answer"
    assert second.status == "budget_exhausted" and second.model_calls == 0


async def test_unknown_cost_under_cost_ceiling_blocks(fake_provider):
    b = Budget(max_requests=10, max_cost=1.0, price_table=None)
    out = await run(fake_provider, "fake-solver", "q1", budget=b)
    assert out.status == "budget_exhausted"


async def test_prompts_contain_no_private_information(fake_provider, tmp_path, monkeypatch):
    log = tmp_path / "log.jsonl"
    monkeypatch.setenv("FAKE_LOG", str(log))
    first = await run(fake_provider, "fake-solver", "q3a", system="reasoning")
    prev = {"choice": first.choice, "confidence": first.confidence}
    await predict(
        provider(fake_provider, "fake-solver"),
        "reasoning",
        payload("q3b", prev),
        "choice",
        time_limit=20,
        model_timeout=8,
        budget=None,
    )
    for key in ("q1", "q2", "q3c", "q4"):
        await run(fake_provider, "fake-agent", key, system="agent")
    sent = log.read_text()
    assert sent
    for q in PACK["questions"]:
        assert q["reveal"]["rule"] not in sent
        for o in q["options"]:
            assert o["label"] not in sent  # option descriptions (rule names) are never sent
    # No answer key, target, seed, task id or labels.
    for needle in ('"correct"', "task_id", "live-0", PACK["hash"], "Clé", "ÉTAPE"):
        assert needle not in sent, needle
    # Q3a's prompt never contains the clue or the fresh transfer test.
    lines = [json.loads(line) for line in sent.splitlines()]
    q3a_prompt = json.dumps(lines[0])
    clue = json.dumps(Q["q3b"]["examples"][2]["input"]).replace(" ", "")
    fresh = json.dumps(Q["q3c"]["test"]).replace(" ", "")
    assert clue not in q3a_prompt.replace(" ", "")
    assert fresh not in q3a_prompt.replace(" ", "")
    # Every system sees the same vocabulary block.
    assert all(
        "Vocabulary" in json.dumps(entry) or "vocabulary" in json.dumps(entry).lower() for entry in lines
    )


async def test_record_then_replay_is_byte_identical(fake_provider, tmp_path):
    store = ReplayStore(tmp_path)
    rec = RecordingProvider(provider(fake_provider, "fake-solver"), store, "r.jsonl")
    live = await predict(
        rec, "standard", payload("q1"), "choice", time_limit=20, model_timeout=8, budget=None
    )
    inner = provider(fake_provider, "fake-solver")
    rep = ReplayProvider(store, inner.provider_name, inner.model, inner.settings(), speed=0.0)
    again = await predict(
        rep, "standard", payload("q1"), "choice", time_limit=20, model_timeout=8, budget=None
    )
    assert again.choice == live.choice and again.calls[0].source_mode == "replay"
    # A different request (e.g. modified prompt payload) has no recording: never substituted.
    other = await predict(
        rep, "standard", payload("q2"), "choice", time_limit=20, model_timeout=8, budget=None
    )
    assert other.status == "unavailable"


def test_replay_key_changes_with_model_settings_tools_or_prompt():
    conv = Conversation(system="s")
    conv.add_user("x")
    tool = ToolSpec("verify_candidate", "", {})
    a = request_key("openai_compat", "m1", {"t": 0}, conv, None)
    assert a == request_key("openai_compat", "m1", {"t": 0}, conv, None)
    assert a != request_key("openai_compat", "m2", {"t": 0}, conv, None)
    assert a != request_key("openai_compat", "m1", {"t": 1}, conv, None)
    assert a != request_key("openai_compat", "m1", {"t": 0}, conv, [tool])
    conv2 = Conversation(system="s")
    conv2.add_user("y")
    assert a != request_key("openai_compat", "m1", {"t": 0}, conv2, None)


def test_live_mode_requires_configuration(tmp_path):
    s = make_settings(tmp_path, 1, ai_mode="live")
    assert config_problem(s, "standard") is not None
    s2 = make_settings(
        tmp_path, 1, ai_mode="live", standard_base_url="https://api.example.org/v1", standard_model="m"
    )
    assert "API_KEY" in config_problem(s2, "standard")
    s3 = make_settings(
        tmp_path, 1, ai_mode="live", reasoning_provider="anthropic", reasoning_model="claude-opus-5-5"
    )
    assert config_problem(s3, "agent") is not None  # agent inherits the reasoning configuration


def test_factory_never_substitutes_simulation_for_live(tmp_path):
    from app.ai.base import ProviderError

    s = make_settings(tmp_path, 1, ai_mode="live")
    with pytest.raises(ProviderError):
        make_provider(s, "standard", "live")


def test_parsers_are_strict():
    opts = [{"letter": x, "grid": [[1]]} for x in "ABC"] + [{"letter": "D", "grid": None}]
    assert parse_choice('{"choice":"B","confidence":70}', opts) == ("answer", "B", 70)
    assert parse_choice('{"status":"insufficient_information","confidence":40}', opts)[1] == "D"
    for bad in (
        '{"choice":"E"}',
        "B",
        '{"choice":"B","confidence":"high"}',
        '{"choice":"B","confidence":101}',
        "[]",
    ):
        with pytest.raises(ValueError):
            parse_choice(bad, opts)
    assert parse_grid('```json\n{"status":"answer","grid":[[1,0],[0,2]],"confidence":50}\n```', 2, 2)[1] == [
        [1, 0],
        [0, 2],
    ]
    for bad in (
        '{"status":"answer","grid":[[1,0]],"confidence":5}',
        '{"status":"answer","grid":[[1,9],[0,0]],"confidence":5}',
        '{"status":"answer","grid":[[true,0],[0,0]],"confidence":5}',
    ):
        with pytest.raises(ValueError):
            parse_grid(bad, 2, 2)


def test_verifier_rejects_malicious_and_oversized_input():
    public = payload("q4")
    for args in (
        {"program": ["__import__('os')"]},
        {"program": ["rotate_cw"] * 9},
        {"program": "rotate_cw"},
        {
            "program": [
                {"if": "has_3", "then": "rotate_cw", "else": {"if": "has_4", "then": "x", "else": "y"}}
            ]
        },
        {"program": ["rotate_cw"], "skill": "Z"},
        {"program": ["a" * 5000]},
    ):
        r = verify_candidate(public, args)
        assert r["status"] != "ok", args
    ok = verify_candidate(public, {"program": ["rotate_cw"], "apply_to_test": True})
    assert ok["status"] == "ok" and "test_prediction" in ok and ok["all_match"] in (True, False)


def test_simulation_is_labelled(tmp_path):
    s = make_settings(tmp_path, 1)
    p = make_provider(s, "standard", "simulation")
    assert p.source_mode == "simulation"
