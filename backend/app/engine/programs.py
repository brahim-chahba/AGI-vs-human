"""Programs: ordered lists of registered operations, applied left to right.

A step is either an operation name or a conditional with an explicit predicate:
    {"if": "has_3", "then": "rotate_cw", "else": "mirror_lr"}
Conditionals cannot nest. Untrusted programs (from a model) go through
`parse_program`, which validates names, types, length and nesting and never
evaluates anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .grid import Grid
from .operations import DESCRIPTIONS, OPERATIONS, PREDICATE_DESCRIPTIONS, PREDICATES, OperationError


@dataclass(frozen=True)
class Cond:
    pred: str
    then: str
    other: str

    def to_json(self) -> dict[str, str]:
        return {"if": self.pred, "then": self.then, "else": self.other}


Step = str | Cond
Program = tuple[Step, ...]

MAX_PROGRAM_LENGTH = 4


class ProgramError(ValueError):
    """The program is malformed or uses unsupported operations."""


def parse_step(raw: Any) -> Step:
    if isinstance(raw, str):
        if raw not in OPERATIONS:
            raise ProgramError(f"unsupported operation: {raw[:40]!r}")
        return raw
    if isinstance(raw, dict):
        if set(raw.keys()) != {"if", "then", "else"}:
            raise ProgramError("conditional step needs exactly the keys if, then, else")
        pred, then, other = raw["if"], raw["then"], raw["else"]
        if not isinstance(pred, str) or pred not in PREDICATES:
            raise ProgramError("unsupported predicate")
        for x in (then, other):
            if not isinstance(x, str):
                raise ProgramError("conditional branches must be single operation names (no nesting)")
            if x not in OPERATIONS:
                raise ProgramError(f"unsupported operation: {x[:40]!r}")
        return Cond(pred, then, other)
    raise ProgramError("a step must be an operation name or a conditional object")


def parse_program(raw: Any, max_length: int = MAX_PROGRAM_LENGTH) -> Program:
    if not isinstance(raw, list):
        raise ProgramError("program must be a list of steps")
    if len(raw) == 0:
        raise ProgramError("program is empty")
    if len(raw) > max_length:
        raise ProgramError(f"program longer than {max_length} steps")
    return tuple(parse_step(s) for s in raw)


def apply_step(step: Step, g: Grid) -> Grid:
    if isinstance(step, Cond):
        branch = step.then if PREDICATES[step.pred](g) else step.other
        return OPERATIONS[branch](g)
    return OPERATIONS[step](g)


def apply_program(program: Program, g: Grid) -> Grid:
    for step in program:
        g = apply_step(step, g)
    return g


def try_apply(program: Program, g: Grid) -> Grid | None:
    try:
        return apply_program(program, g)
    except OperationError:
        return None


def program_to_json(program: Program) -> list[Any]:
    return [s.to_json() if isinstance(s, Cond) else s for s in program]


def program_from_json(raw: list[Any]) -> Program:
    return parse_program(raw, max_length=8)


def describe_step(step: Step, lang: str = "fr") -> str:
    i = 0 if lang == "fr" else 1
    if isinstance(step, Cond):
        if lang == "fr":
            return (
                f"si {PREDICATE_DESCRIPTIONS[step.pred][0]} : {DESCRIPTIONS[step.then][0]}, "
                f"sinon : {DESCRIPTIONS[step.other][0]}"
            )
        return (
            f"if {PREDICATE_DESCRIPTIONS[step.pred][1]}: {DESCRIPTIONS[step.then][1]}; "
            f"otherwise: {DESCRIPTIONS[step.other][1]}"
        )
    return DESCRIPTIONS[step][i]


def describe_program(program: Program, lang: str = "fr") -> str:
    sep = ", puis " if lang == "fr" else ", then "
    return sep.join(describe_step(s, lang) for s in program)
