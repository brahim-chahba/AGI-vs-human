"""Request and cost ceilings. Unknown cost is N/A, never zero."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class BudgetExhausted(RuntimeError):
    pass


def load_price_table(path: str) -> dict[str, Any] | None:
    """Optional operator-supplied, dated rate table:
    {"date": "YYYY-MM-DD", "currency": "USD", "models": {"<model>": {"input_per_mtok": x, "output_per_mtok": y}}}
    Prices are never hard-coded in the application."""
    if not path:
        return None
    p = Path(path)
    if not p.exists():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    if "date" not in data or "models" not in data:
        raise ValueError("price table needs 'date' and 'models'")
    return data


@dataclass
class Budget:
    max_requests: int | None
    max_cost: float | None = None
    price_table: dict[str, Any] | None = None
    requests_used: int = 0
    cost_used: float | None = 0.0
    unknown_cost_calls: int = 0
    reserved: int = 0
    notes: list[str] = field(default_factory=list)

    def cost_of(self, model: str, usage: dict[str, int]) -> float | None:
        if not self.price_table:
            return None
        rate = self.price_table.get("models", {}).get(model)
        if not rate:
            return None
        return (
            usage.get("input_tokens", 0) / 1e6 * rate["input_per_mtok"]
            + usage.get("output_tokens", 0) / 1e6 * rate["output_per_mtok"]
        )

    def reserve(self, model: str | None = None) -> None:
        if self.max_cost is not None and model is not None and self.cost_of(model, {}) is None:
            raise BudgetExhausted(
                f"cost ceiling set but no dated rate for model {model!r}: refusing to spend blindly"
            )
        if self.max_requests is not None and self.requests_used + self.reserved >= self.max_requests:
            raise BudgetExhausted("request ceiling reached")
        if self.max_cost is not None:
            if self.cost_used is None:
                raise BudgetExhausted(
                    "cost ceiling set but the cost of a previous call is unknown (no dated rate)"
                )
            if self.cost_used >= self.max_cost:
                raise BudgetExhausted("cost ceiling reached")
        self.reserved += 1

    def commit(self, model: str, usage: dict[str, int] | None) -> None:
        self.reserved = max(0, self.reserved - 1)
        self.requests_used += 1
        c = self.cost_of(model, usage or {})
        if c is None:
            self.unknown_cost_calls += 1
            if self.max_cost is not None:
                # A cost ceiling cannot be enforced without a rate: stop rather than spend blindly.
                self.cost_used = None
        elif self.cost_used is not None:
            self.cost_used += c

    def release(self) -> None:
        self.reserved = max(0, self.reserved - 1)

    def snapshot(self) -> dict[str, Any]:
        return {
            "max_requests": self.max_requests,
            "requests_used": self.requests_used,
            "max_cost": self.max_cost,
            "cost_used": self.cost_used if self.price_table else None,
            "price_table_date": (self.price_table or {}).get("date"),
            "unknown_cost_calls": self.unknown_cost_calls,
        }
