"""Prompt construction and strict response parsing.

Every prompt is built from an explicit public payload (an allowlist of visible
evidence). Nothing private — program, expected grid, future clue, seed, solver
answer, task identifier or class predictions — is ever an input here.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..engine.grid import GridError, to_grid
from ..engine.operations import DESCRIPTIONS, PREDICATE_DESCRIPTIONS

LEGEND = "0 = empty, 1 = blue, 2 = orange, 3 = green, 4 = purple"

COMMON_INSTRUCTION = (
    "Solve the grid task using only the evidence provided. An integer matrix represents the board. "
    "Zero is empty. Preserve all cells and coordinates required by the task. When the current evidence "
    "supports conflicting outputs, you may answer insufficient_information. Otherwise return the complete "
    "predicted matrix. Output one JSON object with status, grid and confidence. Do not include a chain of "
    "thought, Markdown or other text."
)

CHOICE_INSTRUCTION = (
    "Solve the grid task using only the evidence provided. An integer matrix represents the board. "
    "Zero is empty. Four candidate outputs are labelled A to D; exactly one follows the rule supported by the "
    "evidence unless an option says insufficient_information and the evidence supports conflicting outputs. "
    'Output one JSON object: {"choice": "A"|"B"|"C"|"D", "confidence": integer 0-100}. '
    "Do not include a chain of thought, Markdown or other text."
)


def vocabulary_text() -> str:
    ops = "\n".join(f"- {name}: {en}" for name, (_fr, en) in DESCRIPTIONS.items())
    preds = "\n".join(f"- {name}: {en}" for name, (_fr, en) in PREDICATE_DESCRIPTIONS.items())
    return (
        "Published operation vocabulary (programs apply left to right; objects are 4-connected single-colour "
        f'components):\n{ops}\nConditional step form: {{"if": <predicate>, "then": <operation>, "else": <operation>}} '
        f"with predicates:\n{preds}"
    )


AGENT_ADDENDUM = (
    "You may call the tool verify_candidate to test a candidate program (a list of operation names from the "
    "vocabulary) against the visible examples. It reports which examples the program reproduces. It cannot see "
    "any answer. With apply_to_test=true it also returns the program's output on the test input, with no "
    "correctness flag. At most {max_calls} tool calls. When done, reply with the final JSON object only."
)


def system_prompt(fmt: str, with_tool: bool, max_calls: int) -> str:
    base = COMMON_INSTRUCTION if fmt == "grid" else CHOICE_INSTRUCTION
    parts = [base, vocabulary_text()]
    if with_tool:
        parts.append(AGENT_ADDENDUM.format(max_calls=max_calls))
    return "\n\n".join(parts)


def _grid_text(g: list[list[int]]) -> str:
    return json.dumps(g, separators=(",", ":"))


def user_prompt(payload: dict[str, Any], fmt: str) -> str:
    """payload keys (all public): instruction, examples, test_input, output_height, output_width,
    options (choice format), previous_answer (revision only), new_example_index (revision only)."""
    lines = [f"Task: {payload['instruction']}", f"Legend: {LEGEND}", ""]
    for i, ex in enumerate(payload["examples"], start=1):
        tag = f" (skill {ex['skill']})" if ex.get("skill") else ""
        h, w = len(ex["input"]), len(ex["input"][0])
        lines.append(f"Example {i}{tag}, {h}x{w}:")
        lines.append(f"input = {_grid_text(ex['input'])}")
        lines.append(f"output = {_grid_text(ex['output'])}")
    lines.append("")
    lines.append(
        f"Test input ({payload['output_height']}x{payload['output_width']}): {_grid_text(payload['test_input'])}"
    )
    if payload.get("new_example_index"):
        lines.append(
            f"Note: example {payload['new_example_index']} is new evidence added since your earlier answer."
        )
    if payload.get("previous_answer") is not None:
        lines.append(
            f"Your earlier answer to this same test input, under less evidence: {json.dumps(payload['previous_answer'])}"
        )
    if fmt == "choice":
        lines.append("")
        lines.append("Options:")
        for opt in payload["options"]:
            if opt.get("grid") is None:
                lines.append(f"{opt['letter']}: insufficient_information")
            else:
                lines.append(f"{opt['letter']}: {_grid_text(opt['grid'])}")
        lines.append('Answer with {"choice": <letter>, "confidence": <0-100>}.')
    else:
        lines.append(
            f'Answer with {{"status": "answer", "grid": <{payload["output_height"]}x{payload["output_width"]} matrix>, '
            '"confidence": <0-100>} or {"status": "insufficient_information", "grid": null, "confidence": <0-100>}.'
        )
    return "\n".join(lines)


RETRY_MESSAGE = (
    "Your previous output did not match the required JSON format. Reply with only the JSON object."
)


class ParseError(ValueError):
    pass


_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.S)


def _load(text: str) -> dict[str, Any]:
    t = (text or "").strip()
    m = _FENCE.match(t)
    if m:
        t = m.group(1)
    if len(t) > 20_000:
        raise ParseError("output too long")
    try:
        obj = json.loads(t)
    except json.JSONDecodeError as e:
        raise ParseError(f"invalid JSON: {e.msg}") from e
    if not isinstance(obj, dict):
        raise ParseError("output is not a JSON object")
    return obj


def _confidence(v: Any) -> int | None:
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int | float) or not (0 <= v <= 100):
        raise ParseError("confidence must be a number from 0 to 100")
    return int(round(v))


def parse_choice(text: str, options: list[dict[str, Any]]) -> tuple[str, str, int | None]:
    """Returns (response_status, letter, confidence)."""
    obj = _load(text)
    letters = {o["letter"]: o for o in options}
    insuff = [o["letter"] for o in options if o.get("grid") is None]
    status = obj.get("status", "answer")
    choice = obj.get("choice")
    if status == "insufficient_information" and choice is None:
        if not insuff:
            raise ParseError("insufficient_information is not an available option")
        choice = insuff[0]
    if not isinstance(choice, str) or choice.strip().upper() not in letters:
        raise ParseError("choice must be one of the option letters")
    letter = choice.strip().upper()
    rs = "insufficient_information" if letters[letter].get("grid") is None else "answer"
    return rs, letter, _confidence(obj.get("confidence"))


def parse_grid(text: str, height: int, width: int) -> tuple[str, list[list[int]] | None, int | None]:
    obj = _load(text)
    status = obj.get("status")
    conf = _confidence(obj.get("confidence"))
    if status == "insufficient_information":
        return "insufficient_information", None, conf
    if status != "answer":
        raise ParseError("status must be answer or insufficient_information")
    try:
        g = to_grid(obj.get("grid"))
    except GridError as e:
        raise ParseError(f"invalid grid: {e}") from e
    if len(g) != height or len(g[0]) != width:
        raise ParseError(f"grid must be {height}x{width}")
    return "answer", [list(r) for r in g], conf
