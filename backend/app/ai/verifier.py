"""The only tool the agent can call: verify_candidate.

It executes registered operations on the PUBLIC examples it is given. It has no
access to hidden answers, future phases or anything else: its only inputs are
the public payload and the (untrusted, validated) arguments.
"""

from __future__ import annotations

import json
from typing import Any

from ..engine.grid import Grid, diff_cells, to_grid, to_list
from ..engine.operations import OperationError
from ..engine.programs import MAX_PROGRAM_LENGTH, ProgramError, apply_program, parse_program
from .base import ToolSpec

MAX_ARGS_BYTES = 2048

VERIFY_TOOL = ToolSpec(
    name="verify_candidate",
    description=(
        "Run a candidate program (list of operation names from the published vocabulary, applied left to right) "
        "on the visible examples and report which ones it reproduces. Optional skill ('A', 'B' or 'C') restricts "
        "the check to that skill's isolated demonstrations. apply_to_test=true also returns the program's output "
        "on the test input (no correctness information)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "program": {
                "type": "array",
                "maxItems": MAX_PROGRAM_LENGTH,
                "items": {
                    "anyOf": [
                        {"type": "string"},
                        {
                            "type": "object",
                            "properties": {
                                "if": {"type": "string"},
                                "then": {"type": "string"},
                                "else": {"type": "string"},
                            },
                            "required": ["if", "then", "else"],
                            "additionalProperties": False,
                        },
                    ]
                },
            },
            "skill": {"type": "string", "enum": ["A", "B", "C"]},
            "apply_to_test": {"type": "boolean"},
        },
        "required": ["program"],
        "additionalProperties": False,
    },
)


def verify_candidate(public: dict[str, Any], args: Any) -> dict[str, Any]:
    """Deterministic, bounded verification. Never raises on bad input: returns status 'rejected'."""
    try:
        size = len(json.dumps(args))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "arguments are not JSON"}
    if size > MAX_ARGS_BYTES:
        return {"status": "rejected", "error": f"arguments larger than {MAX_ARGS_BYTES} bytes"}
    if not isinstance(args, dict):
        return {"status": "rejected", "error": "arguments must be an object"}
    extra = set(args) - {"program", "skill", "apply_to_test"}
    if extra:
        return {"status": "rejected", "error": f"unknown argument(s): {sorted(extra)[:3]}"}
    try:
        program = parse_program(args.get("program"))
    except ProgramError as e:
        return {"status": "rejected", "error": str(e)}
    skill = args.get("skill")
    if skill is not None and skill not in ("A", "B", "C"):
        return {"status": "rejected", "error": "skill must be A, B or C"}
    apply_to_test = args.get("apply_to_test", False)
    if not isinstance(apply_to_test, bool):
        return {"status": "rejected", "error": "apply_to_test must be a boolean"}

    results = []
    compatible = 0
    checked = 0
    for i, ex in enumerate(public["examples"], start=1):
        if skill is not None and ex.get("skill") != skill:
            continue
        checked += 1
        inp: Grid = to_grid(ex["input"])
        out: Grid = to_grid(ex["output"])
        try:
            pred = apply_program(program, inp)
        except OperationError as e:
            results.append({"example": i, "match": False, "error": f"not applicable: {e}"})
            continue
        diff = diff_cells(pred, out)
        match = diff == []
        compatible += int(match)
        item: dict[str, Any] = {"example": i, "match": match}
        if not match:
            item["mismatched_cells"] = len(diff) if diff is not None else "shape differs"
            item["predicted"] = to_list(pred)
        results.append(item)
    if checked == 0:
        return {"status": "rejected", "error": "no visible example for this skill"}
    out_obj: dict[str, Any] = {
        "status": "ok",
        "program": args.get("program"),
        "examples_checked": checked,
        "compatible_examples": compatible,
        "all_match": compatible == checked,
        "results": results,
    }
    if apply_to_test:
        try:
            out_obj["test_prediction"] = to_list(apply_program(program, to_grid(public["test_input"])))
        except OperationError as e:
            out_obj["test_prediction"] = None
            out_obj["test_error"] = f"not applicable: {e}"
    return out_obj
