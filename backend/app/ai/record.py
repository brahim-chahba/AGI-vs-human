"""Freeze a recorded replay for a private pack before class (deliberate live calls).

    python -m app.cli record-replay --pack rehearsal-v1

Runs each AI system once per phase of the pack, exactly as in a live game
(same public payloads, same prompts, same settings), and appends every genuine
provider response to REPLAY_DIR/<pack-hash>.jsonl. In class, AI_MODE=replay
serves those responses only for byte-identical requests.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from ..config import Settings
from ..engine.packs import load_pack
from ..sessions.rules import QUESTION_ORDER
from ..sessions.service import AI_LATE_ALLOWANCE_S, ai_payload
from .base import SYSTEMS, ProviderError
from .budget import Budget, load_price_table
from .factory import make_provider, provider_config
from .replay import ReplayStore
from .runner import Run


async def record_pack(
    s: Settings, pack_id: str, systems: tuple[str, ...] = SYSTEMS, transport: Any = None
) -> dict[str, Any]:
    if s.ai_mode != "live":
        raise RuntimeError("Recording needs AI_MODE=live (deliberate, billable provider calls).")
    pack = load_pack(pack_id)
    store = ReplayStore(s.replay_dir)
    filename = f"{pack['id']}-{pack['hash'][:12]}.jsonl"
    budget = Budget(s.max_provider_requests, s.max_run_cost, load_price_table(s.price_table_path))
    qdefs = {q["key"]: q for q in pack["questions"]}
    previous: dict[str, dict[str, Any] | None] = {}
    summary: dict[str, Any] = {
        "file": str(store.dir / filename),
        "pack": pack["id"],
        "hash": pack["hash"],
        "results": [],
    }
    for key in QUESTION_ORDER:
        qd = qdefs[key]
        for system in systems:
            payload = ai_payload(qd, key, previous.get(system) if key == "q3b" else None)
            try:
                provider = make_provider(
                    s, system, "live", replay_store=store, record_file=filename, transport=transport
                )
            except ProviderError as e:
                summary["results"].append(
                    {"key": key, "system": system, "status": "unavailable", "error": str(e)}
                )
                continue
            limit = qd["window_s"] + AI_LATE_ALLOWANCE_S
            if system == "agent":
                limit = min(limit, s.agent_time_limit_seconds + AI_LATE_ALLOWANCE_S)
            run = Run(
                provider,
                payload,
                "choice",
                time_limit=limit,
                model_timeout=s.model_timeout_seconds,
                budget=budget,
                max_tool_calls=s.max_tool_calls,
            )
            out = await run.run(system)
            if key == "q3a":
                previous[system] = (
                    {
                        "choice": out.choice,
                        **({"confidence": out.confidence} if out.confidence is not None else {}),
                    }
                    if out.choice
                    else None
                )
            summary["results"].append(
                {
                    "key": key,
                    "system": system,
                    "status": out.status,
                    "choice": out.choice,
                    "latency_ms": out.latency_ms,
                    "model_calls": out.model_calls,
                    "tool_calls": out.tool_calls,
                }
            )
    summary["budget"] = budget.snapshot()
    summary["recorded_at"] = datetime.now(UTC).isoformat()
    summary["models"] = {sys_: provider_config(s, sys_)["model"] for sys_ in systems}
    # Small companion file: lets the offline rehearsal show these genuine recorded choices, labelled as such.
    (store.dir / filename.replace(".jsonl", ".summary.json")).write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return summary
