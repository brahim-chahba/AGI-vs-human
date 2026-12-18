"""Finite candidate families and their filtering against visible examples.

`explore` runs a breadth-first search over programs, de-duplicating on the
behaviour of each program on every input of interest (demo inputs plus test
inputs). Two programs with identical behaviour on all those inputs make the
same predictions, so keeping the shortest witness loses nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from .grid import Grid
from .operations import OPERATIONS, PREDICATES, OperationError
from .programs import Cond, Program, Step, apply_step

PLAIN_STEPS: tuple[str, ...] = tuple(OPERATIONS.keys())
SELECTION_FAMILY: tuple[str, ...] = ("keep_1", "keep_2", "keep_3", "keep_4", "keep_smallest", "keep_largest")


def conditional_steps(ops: Sequence[str] = PLAIN_STEPS) -> list[Cond]:
    return [Cond(p, a, b) for p in PREDICATES for a in ops for b in ops if a != b]


@dataclass(frozen=True)
class Family:
    """A finite candidate family: plain programs up to `depth`, plus optional single conditional steps."""

    name: str
    ops: tuple[str, ...] = PLAIN_STEPS
    depth: int = 2
    conditionals: bool = False

    def describe(self) -> str:
        extra = " + single conditional steps" if self.conditionals else ""
        return f"{self.name}: programs of length 1..{self.depth} over {len(self.ops)} operations{extra}"


def explore(inputs: Sequence[Grid], steps: Sequence[Step], depth: int) -> dict[tuple[Grid, ...], Program]:
    """Map each reachable behaviour (tuple of outputs, one per input) to its shortest program.

    The identity behaviour (empty program) is excluded from the result.
    """
    start = tuple(inputs)
    seen: dict[tuple[Grid, ...], Program] = {start: ()}
    frontier: dict[tuple[Grid, ...], Program] = {start: ()}
    for _ in range(depth):
        nxt: dict[tuple[Grid, ...], Program] = {}
        for state, prog in frontier.items():
            for s in steps:
                try:
                    ns = tuple(apply_step(s, g) for g in state)
                except OperationError:
                    continue
                if ns in seen:
                    continue
                seen[ns] = prog + (s,)
                nxt[ns] = seen[ns]
        frontier = nxt
        if not frontier:
            break
    del seen[start]
    return seen


@dataclass
class Analysis:
    survivors: list[Program] = field(default_factory=list)
    # One entry per test input: distinct predicted grids -> a witness program.
    predictions: list[dict[Grid, Program]] = field(default_factory=list)

    def distinct(self, test_index: int = 0) -> int:
        return len(self.predictions[test_index]) if self.predictions else 0


def analyse(
    examples: Sequence[tuple[Grid, Grid]],
    tests: Sequence[Grid],
    family: Family,
) -> Analysis:
    """Filter the family against the examples and collect distinct test predictions."""
    inputs = [i for i, _ in examples] + list(tests)
    n_ex = len(examples)
    targets = tuple(o for _, o in examples)
    behaviours = dict(explore(inputs, family.ops, family.depth))
    if family.conditionals:
        for state, prog in explore(inputs, conditional_steps(family.ops), 1).items():
            behaviours.setdefault(state, prog)
    res = Analysis(predictions=[{} for _ in tests])
    for state, prog in behaviours.items():
        if state[:n_ex] == targets:
            res.survivors.append(prog)
            for k in range(len(tests)):
                res.predictions[k].setdefault(state[n_ex + k], prog)
    # Programs consistent with the examples but undefined on a test input never
    # reach here (they raise), so they make no prediction.
    return res


def minimal_depth(pairs: Sequence[tuple[Grid, Grid]], family: Family) -> int | None:
    """Length of the shortest program in the family that maps every input to its output."""
    inputs = [i for i, _ in pairs]
    targets = tuple(o for _, o in pairs)
    start = tuple(inputs)
    if start == targets:
        return 0
    seen = {start}
    frontier = [start]
    for d in range(1, family.depth + 1):
        nxt = []
        for state in frontier:
            for s in family.ops:
                try:
                    ns = tuple(apply_step(s, g) for g in state)
                except OperationError:
                    continue
                if ns == targets:
                    return d
                if ns not in seen:
                    seen.add(ns)
                    nxt.append(ns)
        frontier = nxt
    if family.conditionals:
        for cs in conditional_steps(family.ops):
            try:
                if tuple(apply_step(cs, g) for g in inputs) == targets:
                    return 1
            except OperationError:
                continue
    return None


def selection_analysis(examples: Sequence[tuple[Grid, Grid]], test: Grid) -> dict[str, Grid | None]:
    """Controlled ambiguity family: which selection rules fit, and what each predicts."""
    out: dict[str, Grid | None] = {}
    for name in SELECTION_FAMILY:
        op = OPERATIONS[name]
        try:
            if all(op(i) == o for i, o in examples):
                try:
                    out[name] = op(test)
                except OperationError:
                    out[name] = None
        except OperationError:
            continue
    return out
