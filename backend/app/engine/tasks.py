"""Task model shared by the live packs and the automated benchmark.

A Task holds private data (program, expected outputs). Public views are always
built by explicit allowlists (see `public_view`), never by scrubbing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .grid import Grid, sha256, to_grid, to_list
from .programs import Program, program_from_json, program_to_json

ENGINE_VERSION = "bt-engine-1.0.0"


@dataclass
class Example:
    input: Grid
    output: Grid
    skill: str | None = None  # "A", "B", "C" for isolated skill demonstrations

    def to_json(self) -> dict[str, Any]:
        d: dict[str, Any] = {"input": to_list(self.input), "output": to_list(self.output)}
        if self.skill:
            d["skill"] = self.skill
        return d

    @staticmethod
    def from_json(d: dict[str, Any]) -> Example:
        return Example(to_grid(d["input"]), to_grid(d["output"]), d.get("skill"))


@dataclass
class Query:
    key: str  # e.g. "test", "initial", "revision", "transfer", "ref", "shift"
    input: Grid
    expected: Grid | None  # None = intentionally ungraded (ambiguous initial phase)
    visible: list[int]  # indices of the examples visible for this query
    primary: bool = False
    revises: str | None = None  # key of the earlier query this one revisits with new evidence
    intended_status: str = "answer"  # "insufficient_information" for the ambiguous initial phase

    def to_json(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "input": to_list(self.input),
            "expected": to_list(self.expected) if self.expected is not None else None,
            "visible": self.visible,
            "primary": self.primary,
            "revises": self.revises,
            "intended_status": self.intended_status,
        }

    @staticmethod
    def from_json(d: dict[str, Any]) -> Query:
        return Query(
            key=d["key"],
            input=to_grid(d["input"]),
            expected=to_grid(d["expected"]) if d.get("expected") is not None else None,
            visible=list(d["visible"]),
            primary=bool(d.get("primary")),
            revises=d.get("revises"),
            intended_status=d.get("intended_status", "answer"),
        )


@dataclass
class Task:
    id: str
    family: str  # induction | composition | ambiguity | shift
    subtype: str  # e.g. "single", "two_step", "three_step", "conditional", "color_target", "5x5->7x7"
    condition: str | None  # composition: "recombine_skills" | "infer_composed"
    split: str  # rehearsal | live | benchmark | dev
    program: Program
    examples: list[Example]
    queries: list[Query]
    instruction_en: str
    instruction_fr: str
    meta: dict[str, Any] = field(default_factory=dict)

    def content_hash(self) -> str:
        """Canonical content hash (inputs and visible evidence), independent of seed or id."""
        return sha256(
            {
                "examples": [e.to_json() for e in self.examples],
                "queries": [to_list(q.input) for q in self.queries],
            }
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "family": self.family,
            "subtype": self.subtype,
            "condition": self.condition,
            "split": self.split,
            "program": program_to_json(self.program),
            "examples": [e.to_json() for e in self.examples],
            "queries": [q.to_json() for q in self.queries],
            "instruction_en": self.instruction_en,
            "instruction_fr": self.instruction_fr,
            "meta": self.meta,
            "hash": self.content_hash(),
        }

    @staticmethod
    def from_json(d: dict[str, Any]) -> Task:
        return Task(
            id=d["id"],
            family=d["family"],
            subtype=d["subtype"],
            condition=d.get("condition"),
            split=d["split"],
            program=program_from_json(d["program"]),
            examples=[Example.from_json(e) for e in d["examples"]],
            queries=[Query.from_json(q) for q in d["queries"]],
            instruction_en=d["instruction_en"],
            instruction_fr=d["instruction_fr"],
            meta=d.get("meta", {}),
        )

    def query(self, key: str) -> Query:
        for q in self.queries:
            if q.key == key:
                return q
        raise KeyError(key)


def public_view(task: Task, query_key: str) -> dict[str, Any]:
    """Only the evidence visible for one query. Built from an allowlist."""
    q = task.query(query_key)
    examples = []
    for i in q.visible:
        e = task.examples[i]
        item: dict[str, Any] = {"input": to_list(e.input), "output": to_list(e.output)}
        if e.skill:
            item["skill"] = e.skill
        examples.append(item)
    h, w = len(q.input), len(q.input[0])
    return {
        "instruction": task.instruction_en,
        "examples": examples,
        "test_input": to_list(q.input),
        "output_height": h,
        "output_width": w,
    }
