"""Seeded, validated task generators.

Every generator is deterministic for a given (seed, index) and validates its
output against a finite candidate family before returning it. Attempts are
bounded; exhausting them raises GenerationError with the reason.
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .candidates import Family, analyse, minimal_depth, selection_analysis
from .grid import COLORS, Grid, from_cells, nonzero_count, objects
from .operations import KIND, OPERATIONS, PREDICATES, OperationError
from .programs import Cond, Program, apply_program, apply_step, describe_program
from .tasks import Example, Query, Task

MAX_ATTEMPTS = 400


class GenerationError(RuntimeError):
    pass


def rng_for(*parts: object) -> random.Random:
    h = hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()
    return random.Random(int.from_bytes(h[:8], "big"))


# ---------------------------------------------------------------- shapes
Shape = frozenset[tuple[int, int]]


def _normalize(cells: set[tuple[int, int]] | Shape) -> Shape:
    r0 = min(r for r, _ in cells)
    c0 = min(c for _, c in cells)
    return frozenset((r - r0, c - c0) for r, c in cells)


def _symmetries(s: Shape) -> list[Shape]:
    out = []
    pts = list(s)
    for f in (
        lambda r, c: (c, -r),
        lambda r, c: (-r, -c),
        lambda r, c: (-c, r),
        lambda r, c: (r, -c),
        lambda r, c: (-r, c),
        lambda r, c: (c, r),
        lambda r, c: (-c, -r),
    ):
        out.append(_normalize({f(r, c) for r, c in pts}))
    return out


def is_asymmetric(s: Shape) -> bool:
    """No non-trivial symmetry. 3-cell shapes only need to lack rotational symmetry
    (no 3-cell polyomino is fully asymmetric)."""
    syms = _symmetries(s)
    if len(s) <= 3:
        syms = syms[:3]
    return all(t != s for t in syms)


def random_shape(rng: random.Random, size: int, asymmetric: bool = True) -> Shape:
    for _ in range(200):
        cells = {(0, 0)}
        while len(cells) < size:
            r, c = rng.choice(sorted(cells))
            dr, dc = rng.choice(((1, 0), (-1, 0), (0, 1), (0, -1)))
            cells.add((r + dr, c + dc))
        s = _normalize(cells)
        if max(r for r, _ in s) >= 4 or max(c for _, c in s) >= 4:
            continue  # keep shapes compact (fit a 4x4 box)
        if not asymmetric or size < 3 or is_asymmetric(s):
            return s
    raise GenerationError("could not draw a shape")


@dataclass
class ObjSpec:
    color: int
    size: int
    rows: tuple[int, int] | None = None  # allowed row band for the anchor (inclusive)


def place(rng: random.Random, n: int, specs: Sequence[ObjSpec], asymmetric: bool = True) -> Grid:
    """Place non-touching objects (no shared edge or corner) on an n x n board."""
    for _ in range(80):
        taken: set[tuple[int, int]] = set()
        out: list[tuple[int, int, int]] = []
        ok = True
        for sp in specs:
            shape = random_shape(rng, sp.size, asymmetric and sp.size >= 3)
            h = max(r for r, _ in shape) + 1
            w = max(c for _, c in shape) + 1
            if h > n or w > n:
                ok = False
                break
            positions = [(r, c) for r in range(n - h + 1) for c in range(n - w + 1)]
            if sp.rows is not None:
                lo, hi = sp.rows
                positions = [(r, c) for r, c in positions if lo <= r <= hi]
            rng.shuffle(positions)
            placed = False
            for r0, c0 in positions:
                cells = {(r0 + r, c0 + c) for r, c in shape}
                halo = {(r + dr, c + dc) for r, c in cells for dr in (-1, 0, 1) for dc in (-1, 0, 1)}
                if halo & taken:
                    continue
                taken |= cells
                out.extend((r, c, sp.color) for r, c in cells)
                placed = True
                break
            if not placed:
                ok = False
                break
        if ok:
            return from_cells(n, n, out)
    raise GenerationError("could not place objects")


def random_board(
    rng: random.Random, n: int, k: int | None = None, colors: Sequence[int] | None = None
) -> Grid:
    """2-3 objects with distinct sizes and distinct colours (unique extremes, one object per colour)."""
    k = k or rng.choice((2, 3))
    cols = list(colors) if colors else rng.sample(COLORS, k)
    max_size = 6 if n <= 5 else 7
    sizes = rng.sample(range(2, max_size + 1), k)
    return place(rng, n, [ObjSpec(c, s) for c, s in zip(cols, sizes, strict=False)])


# ---------------------------------------------------------------- input samplers per operation
def sample_input(rng: random.Random, program: Program, n: int) -> Grid:
    ops = [s if isinstance(s, str) else s.then for s in program]
    kinds = {KIND[o] for o in ops}
    if kinds <= {"geometry", "move"} and rng.random() < 0.5:
        k = rng.choice((1, 2))
        cols = rng.sample(COLORS, k)
        sizes = rng.sample(range(3, 6), k)
        return place(rng, n, [ObjSpec(c, s) for c, s in zip(cols, sizes, strict=False)])
    need: list[int] = []
    for o in ops:
        if o == "swap_1_2":
            need += [1, 2]
        elif o == "swap_3_4":
            need += [3, 4]
    need = list(dict.fromkeys(need))[:3]
    k = max(len(need), rng.choice((2, 3)))
    others = [c for c in COLORS if c not in need]
    rng.shuffle(others)
    cols = (need + others)[:k]
    rng.shuffle(cols)
    return random_board(rng, n, k, cols)


def _valid_pair(program: Program, g: Grid) -> Grid | None:
    try:
        out = apply_program(program, g)
    except OperationError:
        return None
    if out == g or nonzero_count(out) == 0:
        return None
    return out


def _intermediates(program: Program, g: Grid) -> list[Grid]:
    out = [g]
    for s in program:
        g = apply_step(s, g)
        out.append(g)
    return out


# ---------------------------------------------------------------- instruction text
def instruction_for(family: str, condition: str | None, program: Program) -> tuple[str, str]:
    if family == "composition" and condition == "recombine_skills":
        labels = "ABC"[: len(program)]
        en_order = ", then ".join(labels)
        fr_order = ", puis ".join(labels)
        return (
            f"Each skill ({', '.join(labels)}) is demonstrated separately. Apply {en_order} to the test input.",
            f"Chaque opération ({', '.join(labels)}) est montrée séparément. Appliquez {fr_order} à la grille de test.",
        )
    if family == "ambiguity":
        return (
            "Infer the rule from the examples and apply it to the test input. "
            "If the evidence supports conflicting outputs, you may answer insufficient_information.",
            "Plusieurs règles sont-elles encore possibles ? Choisissez une réponse et indiquez votre confiance.",
        )
    return (
        "Infer the transformation from the examples and apply it to the test input.",
        "Découvrez la règle à partir des exemples. Reproduisez le résultat dans la grille vide.",
    )


# ---------------------------------------------------------------- families
SINGLE_OPS: tuple[str, ...] = tuple(OPERATIONS.keys())


def _unique_prediction(
    examples: Sequence[tuple[Grid, Grid]], test: Grid, family: Family, expected: Grid
) -> bool:
    a = analyse(examples, [test], family)
    return a.distinct(0) == 1 and next(iter(a.predictions[0])) == expected


def gen_induction(
    seed: object, index: int, op: str, n: int = 5, split: str = "benchmark", n_demos: int = 3
) -> Task:
    rng = rng_for("induction", seed, index, op)
    program: Program = (op,)
    fam = Family("plain-depth2", depth=2)
    for _ in range(MAX_ATTEMPTS):
        try:
            inputs = [sample_input(rng, program, n) for _ in range(n_demos + 1)]
        except GenerationError:
            continue
        if len(set(inputs)) != len(inputs):
            continue
        outs = [_valid_pair(program, g) for g in inputs]
        if any(o is None for o in outs):
            continue
        exs = [(inputs[i], outs[i]) for i in range(n_demos)]
        test, expected = inputs[-1], outs[-1]
        assert expected is not None
        if expected in {o for _, o in exs}:
            continue
        if not _unique_prediction(exs, test, fam, expected):  # type: ignore[arg-type]
            continue
        en, fr = instruction_for("induction", None, program)
        return Task(
            id=f"{split}-induction-{index:03d}",
            family="induction",
            subtype="single",
            condition=None,
            split=split,
            program=program,
            examples=[Example(i, o) for i, o in exs],  # type: ignore[arg-type]
            queries=[Query("test", test, expected, list(range(n_demos)), primary=True)],
            instruction_en=en,
            instruction_fr=fr,
            meta={"validation_family": fam.describe(), "effective_depth": 1, "grid_size": n},
        )
    raise GenerationError(f"induction {op}: attempts exhausted")


def gen_composition(
    seed: object,
    index: int,
    program: Program,
    condition: str,
    n: int = 5,
    split: str = "benchmark",
) -> Task:
    rng = rng_for("composition", seed, index, repr(program), condition)
    depth = len(program)
    fam = Family(f"plain-depth{max(depth, 2)}", depth=max(depth, 2))
    for _ in range(MAX_ATTEMPTS):
        try:
            test = sample_input(rng, program, n)
        except GenerationError:
            continue
        expected = _valid_pair(program, test)
        if expected is None:
            continue
        try:
            inter = _intermediates(program, test)
        except OperationError:
            continue
        if len(set(inter)) != len(inter):
            continue  # a step had no visible effect: redundant on this input
        # No shorter program in the family produces the same test output.
        if minimal_depth([(test, expected)], fam) != depth:
            continue
        examples: list[Example] = []
        if condition == "recombine_skills":
            ok = True
            for k, step in enumerate(program):
                label = "ABC"[k]
                sp: Program = (step,)
                demos: list[tuple[Grid, Grid]] = []
                for _ in range(2):
                    for _t in range(30):
                        try:
                            g = sample_input(rng, sp, n)
                        except GenerationError:
                            continue
                        o = _valid_pair(sp, g)
                        if o is not None and g not in inter and o not in inter:
                            demos.append((g, o))
                            break
                    # Is this skill identified for its point of use?
                    if demos and _unique_prediction(
                        demos, inter[k], Family("plain-depth1", depth=1), inter[k + 1]
                    ):
                        break
                else:
                    ok = False
                if not ok or not demos:
                    ok = False
                    break
                examples += [Example(i, o, label) for i, o in demos]
            if not ok:
                continue
        else:
            demos = []
            for _t in range(60):
                if len(demos) >= 3 + (depth >= 3):
                    break
                try:
                    g = sample_input(rng, program, n)
                except GenerationError:
                    continue
                o = _valid_pair(program, g)
                if o is None or g == test or any(g == d for d, _ in demos):
                    continue
                demos.append((g, o))
            if len(demos) < 3:
                continue
            if expected in {o for _, o in demos}:
                continue
            if not _unique_prediction(demos, test, fam, expected):
                continue
            if minimal_depth(demos + [(test, expected)], fam) != depth:
                continue
            examples = [Example(i, o) for i, o in demos]
        rev = tuple(reversed(program))
        try:
            order_sensitive = apply_program(rev, test) != expected
        except OperationError:
            order_sensitive = True
        en, fr = instruction_for("composition", condition, program)
        sub = {2: "two_step", 3: "three_step"}.get(depth, f"{depth}_step")
        return Task(
            id=f"{split}-composition-{index:03d}",
            family="composition",
            subtype=sub,
            condition=condition,
            split=split,
            program=program,
            examples=examples,
            queries=[Query("test", test, expected, list(range(len(examples))), primary=True)],
            instruction_en=en,
            instruction_fr=fr,
            meta={
                "validation_family": fam.describe(),
                "effective_depth": depth,
                "order_sensitive": order_sensitive,
                "held_out_combination": "+".join(s if isinstance(s, str) else "cond" for s in program),
                "grid_size": n,
                "intermediates": [list(map(list, g)) for g in inter[1:-1]],
            },
        )
    raise GenerationError(f"composition {program}: attempts exhausted")


COND_BRANCH_OPS = ("rotate_cw", "rotate_ccw", "rotate_180", "mirror_lr", "mirror_ud", "swap_1_2", "swap_3_4")


def gen_conditional(seed: object, index: int, n: int = 5, split: str = "benchmark") -> Task:
    rng = rng_for("conditional", seed, index)
    plain = Family("plain-depth2", depth=2)
    fam = Family("plain-depth2+cond", depth=2, conditionals=True)
    for _ in range(MAX_ATTEMPTS):
        pred = rng.choice(sorted(PREDICATES))
        a, b = rng.sample(COND_BRANCH_OPS, 2)
        cond = Cond(pred, a, b)
        program: Program = (cond,)
        pos: list[tuple[Grid, Grid]] = []
        neg: list[tuple[Grid, Grid]] = []
        for _t in range(120):
            if len(pos) >= 3 and len(neg) >= 3:
                break
            try:
                g = random_board(rng, n)
                branch = PREDICATES[pred](g)
            except (GenerationError, OperationError):
                continue
            o = _valid_pair(program, g)
            if o is None:
                continue
            (pos if branch else neg).append((g, o))
        if len(pos) < 3 or len(neg) < 3:
            continue
        test_pair = pos.pop() if rng.random() < 0.5 else neg.pop()
        demos = pos[:2] + neg[:2]
        rng.shuffle(demos)
        test, expected = test_pair
        if expected in {o for _, o in demos} or test in {i for i, _ in demos}:
            continue
        if not _unique_prediction(demos, test, fam, expected):
            continue
        if minimal_depth(demos + [test_pair], plain) is not None:
            continue  # explainable without the condition
        en, fr = instruction_for("composition", "infer_composed", program)
        return Task(
            id=f"{split}-composition-{index:03d}",
            family="composition",
            subtype="conditional",
            condition="infer_composed",
            split=split,
            program=program,
            examples=[Example(i, o) for i, o in demos],
            queries=[Query("test", test, expected, list(range(len(demos))), primary=True)],
            instruction_en=en,
            instruction_fr=fr,
            meta={
                "validation_family": fam.describe(),
                "effective_depth": 1,
                "conditional": cond.to_json(),
                "held_out_combination": f"if {pred}: {a} else {b}",
                "grid_size": n,
            },
        )
    raise GenerationError("conditional: attempts exhausted")


def _two_objects(
    rng: random.Random, n: int, sel: tuple[int, int], other: tuple[int, int], sel_top: bool
) -> Grid:
    """Board with a selected object (colour, size) and one other object, counterbalanced vertically."""
    half = n // 2
    top = (0, max(0, half - 1))
    bottom = (half, n - 1)
    a = ObjSpec(sel[0], sel[1], top if sel_top else bottom)
    b = ObjSpec(other[0], other[1], bottom if sel_top else top)
    return place(rng, n, [a, b])


def gen_ambiguity(seed: object, index: int, target: str, n: int = 5, split: str = "benchmark") -> Task:
    """Three-stage ambiguity task within the selection family.

    target: "keep_<c>", "keep_smallest" or "keep_largest".
    """
    rng = rng_for("ambiguity", seed, index, target)
    target_op = OPERATIONS[target]
    for _ in range(MAX_ATTEMPTS):
        sel_top = (index + _) % 2 == 0
        try:
            if target.startswith("keep_") and target[-1].isdigit():
                c = int(target[-1])
                confound_small = index % 2 == 0  # confound is keep_smallest or keep_largest
                dcols = [x for x in COLORS if x != c]
                rng.shuffle(dcols)

                def sizes(sel_smaller: bool) -> tuple[int, int]:
                    lo = rng.randint(2, 3)
                    hi = rng.randint(lo + 2, 6)
                    return (lo, hi) if sel_smaller else (hi, lo)

                d0 = []
                for k in range(2):
                    s_sel, s_oth = sizes(confound_small)
                    d0.append(_two_objects(rng, n, (c, s_sel), (dcols[k % 2], s_oth), sel_top ^ (k == 1)))
                s_sel, s_oth = sizes(not confound_small)
                q = _two_objects(rng, n, (c, s_sel), (dcols[0], s_oth), not sel_top)
                s_sel, s_oth = sizes(not confound_small)
                extra = _two_objects(rng, n, (c, s_sel), (dcols[1], s_oth), sel_top)
                s_sel, s_oth = sizes(not confound_small)
                fresh = _two_objects(rng, n, (c, s_sel), (dcols[2], s_oth), sel_top)
                subtype = "color_target"
                confound = "keep_smallest" if confound_small else "keep_largest"
            else:
                smallest = target == "keep_smallest"
                cols = list(COLORS)
                rng.shuffle(cols)
                x, y1, y2, z = cols

                def sz(sel_is_target: bool) -> tuple[int, int]:
                    lo = rng.randint(2, 3)
                    hi = rng.randint(lo + 2, 6)
                    # The target object is the smallest (or the largest).
                    return (lo, hi) if smallest == sel_is_target else (hi, lo)

                d0 = []
                for k, yk in enumerate((y1, y2)):
                    s_t, s_o = sz(True)
                    d0.append(_two_objects(rng, n, (x, s_t), (yk, s_o), sel_top ^ (k == 1)))
                # Query: the target-size object is now NOT colour x.
                s_t, s_o = sz(True)
                q = _two_objects(rng, n, (y1, s_t), (x, s_o), not sel_top)
                s_t, s_o = sz(True)
                extra = _two_objects(rng, n, (y2, s_t), (x, s_o), sel_top)
                # Fresh test: change both colours.
                fresh_cols = [cc for cc in COLORS if cc not in (x, y1)]
                rng.shuffle(fresh_cols)
                s_t, s_o = sz(True)
                fresh = _two_objects(rng, n, (fresh_cols[0], s_t), (fresh_cols[1], s_o), sel_top)
                subtype = "size_target"
                confound = f"keep_{x}"
        except GenerationError:
            continue
        try:
            d0_out = [target_op(g) for g in d0]
            q_out = target_op(q)
            extra_out = target_op(extra)
            fresh_out = target_op(fresh)
        except OperationError:
            continue
        initial_ex = list(zip(d0, d0_out, strict=True))
        before = selection_analysis(initial_ex, q)
        preds = {g for g in before.values() if g is not None}
        if target not in before or confound not in before or len(preds) < 2:
            continue
        after = selection_analysis(initial_ex + [(extra, extra_out)], q)
        after_preds = {g for g in after.values() if g is not None}
        if after_preds != {q_out} or confound in after:
            continue
        transfer = selection_analysis(initial_ex + [(extra, extra_out)], fresh)
        if {g for g in transfer.values() if g is not None} != {fresh_out}:
            continue
        all_outs = set(d0_out) | {extra_out}
        if q_out in all_outs or fresh_out in all_outs or len({*d0, q, extra, fresh}) != 5:
            continue
        en, fr = instruction_for("ambiguity", None, (target,))
        return Task(
            id=f"{split}-ambiguity-{index:03d}",
            family="ambiguity",
            subtype=subtype,
            condition=None,
            split=split,
            program=(target,),
            examples=[Example(d0[0], d0_out[0]), Example(d0[1], d0_out[1]), Example(extra, extra_out)],
            queries=[
                Query("initial", q, None, [0, 1], intended_status="insufficient_information"),
                Query("revision", q, q_out, [0, 1, 2], revises="initial"),
                Query("transfer", fresh, fresh_out, [0, 1, 2], primary=True),
            ],
            instruction_en=en,
            instruction_fr=fr,
            meta={
                "validation_family": "selection: keep_1..keep_4, keep_smallest, keep_largest",
                "initial_candidates": sorted(before.keys()),
                "confound": confound,
                "selected_position": "top" if sel_top else "bottom",
                "grid_size": n,
                "effective_depth": 1,
            },
        )
    raise GenerationError(f"ambiguity {target}: attempts exhausted")


def gen_shift(seed: object, index: int, program: Program, big: int, split: str = "benchmark") -> Task:
    rng = rng_for("shift", seed, index, repr(program), big)
    fam = Family("plain-depth2", depth=2)
    for _ in range(MAX_ATTEMPTS):
        try:
            demos_in = [sample_input(rng, program, 5) for _ in range(3)]
            ref = sample_input(rng, program, 5)
            shifted = sample_input(rng, program, big)
        except GenerationError:
            continue
        if len({*demos_in, ref}) != 4:
            continue
        outs = [_valid_pair(program, g) for g in demos_in]
        ref_out = _valid_pair(program, ref)
        shift_out = _valid_pair(program, shifted)
        if any(o is None for o in outs) or ref_out is None or shift_out is None:
            continue
        demos = [(i, o) for i, o in zip(demos_in, outs, strict=True)]
        if ref_out in {o for _, o in demos}:
            continue
        # Same object count on matched queries keeps them comparable.
        if len(objects(ref)) != len(objects(shifted)):
            continue
        a = analyse(demos, [ref, shifted], fam)  # type: ignore[arg-type]
        if a.distinct(0) != 1 or a.distinct(1) != 1:
            continue
        if next(iter(a.predictions[0])) != ref_out or next(iter(a.predictions[1])) != shift_out:
            continue
        order = ["ref", "shift"]
        rng.shuffle(order)
        en, fr = instruction_for("shift", None, program)
        queries = {
            "ref": Query("ref", ref, ref_out, [0, 1, 2], primary=False),
            "shift": Query("shift", shifted, shift_out, [0, 1, 2], primary=True),
        }
        return Task(
            id=f"{split}-shift-{index:03d}",
            family="shift",
            subtype=f"5x5->{big}x{big}",
            condition=None,
            split=split,
            program=program,
            examples=[Example(i, o) for i, o in demos],  # type: ignore[arg-type]
            queries=[queries[k] for k in order],
            instruction_en=en,
            instruction_fr=fr,
            meta={
                "validation_family": fam.describe(),
                "effective_depth": len(program),
                "query_order": order,
                "shift": f"5x5 -> {big}x{big}",
                "grid_size": 5,
                "shift_size": big,
            },
        )
    raise GenerationError(f"shift {program}: attempts exhausted")


# ---------------------------------------------------------------- composition pools and split
def _kinds_ok(prog: tuple[str, ...]) -> bool:
    ks = [KIND[o] for o in prog]
    if len(set(prog)) != len(prog):
        return False
    # Two moves or two colour swaps in a row are trivial; allow two geometries (non-commuting).
    for a, b in zip(ks, ks[1:], strict=False):
        if a == b and a != "geometry":
            return False
    return ks.count("geometry") <= 2 and ks.count("select") <= 1


def composition_pool(length: int) -> list[tuple[str, ...]]:
    core = [o for o in OPERATIONS if not o.startswith("shift_")] + ["shift_right", "shift_down"]
    out: list[tuple[str, ...]] = []

    def rec(prefix: tuple[str, ...]) -> None:
        if len(prefix) == length:
            if _kinds_ok(prefix):
                out.append(prefix)
            return
        for o in core:
            rec(prefix + (o,))

    rec(())
    return out


_PROBES: list[Grid] | None = None


def _probes() -> list[Grid]:
    global _PROBES
    if _PROBES is None:
        rng = rng_for("probes")
        boards: list[Grid] = []
        while len(boards) < 6:
            try:
                boards.append(random_board(rng, 6, 3, rng.sample(COLORS, 3)))
            except GenerationError:
                continue
        _PROBES = boards
    return _PROBES


def is_irreducible(prog: Sequence[str]) -> bool:
    """False when a shorter program reproduces it on generic probe boards (cancellation, shortcuts)."""
    program: Program = tuple(prog)
    pairs = []
    for g in _probes():
        try:
            pairs.append((g, apply_program(program, g)))
        except OperationError:
            continue
    if len(pairs) < 2:
        return False
    d = minimal_depth(pairs, Family("probe", depth=len(program)))
    return d == len(program)


def combination_split(prog: Sequence[str]) -> str:
    """Deterministic split on rule combinations, decided before generating instances."""
    h = int(hashlib.sha256("+".join(prog).encode()).hexdigest(), 16)
    return "live" if h % 5 == 0 else "benchmark"


def pick_programs(rng: random.Random, length: int, split: str, count: int) -> list[tuple[str, ...]]:
    """Irreducible programs of a split, with some non-commuting geometry pairs first.

    Returns up to 3 x count candidates so generation can fall back on the next one.
    """
    pool = [p for p in composition_pool(length) if combination_split(p) == split]
    rng.shuffle(pool)
    geo = [p for p in pool if sum(KIND[o] == "geometry" for o in p) >= 2]
    other = [p for p in pool if p not in geo]
    out: list[tuple[str, ...]] = []
    for p in geo:
        if len(out) >= max(2, count // 3):
            break
        if is_irreducible(p):
            out.append(p)
    for p in other:
        if len(out) >= count * 3:
            break
        if is_irreducible(p):
            out.append(p)
    return out


def first_success(builders: Sequence[Callable[[], Task]]) -> Task:
    last: Exception | None = None
    for b in builders:
        try:
            return b()
        except GenerationError as e:
            last = e
    raise GenerationError(f"all fallbacks failed: {last}")


def describe(task: Task) -> str:
    return describe_program(task.program, "fr")
