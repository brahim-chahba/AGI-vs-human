"""Bounded registry of deterministic grid operations.

Only the operations registered here can ever run. Model-proposed programs are
validated against this registry (see programs.py); nothing is evaluated
dynamically.
"""

from __future__ import annotations

from collections.abc import Callable

from .grid import Grid, from_cells, objects, shape


class OperationError(ValueError):
    """The operation is not applicable to this grid (tie, missing object, border)."""


def _require_square(g: Grid) -> int:
    h, w = shape(g)
    if h != w:
        raise OperationError("rotation requires a square board")
    return h


def rotate_cw(g: Grid) -> Grid:
    """(r, c) -> (c, n-1-r)."""
    n = _require_square(g)
    return tuple(tuple(g[n - 1 - c][r] for c in range(n)) for r in range(n))


def rotate_ccw(g: Grid) -> Grid:
    """(r, c) -> (n-1-c, r)."""
    n = _require_square(g)
    return tuple(tuple(g[c][n - 1 - r] for c in range(n)) for r in range(n))


def rotate_180(g: Grid) -> Grid:
    return tuple(tuple(reversed(row)) for row in reversed(g))


def mirror_lr(g: Grid) -> Grid:
    """(r, c) -> (r, n-1-c)."""
    return tuple(tuple(reversed(row)) for row in g)


def mirror_ud(g: Grid) -> Grid:
    """(r, c) -> (n-1-r, c)."""
    return tuple(reversed(g))


def _swap(a: int, b: int) -> Callable[[Grid], Grid]:
    def op(g: Grid) -> Grid:
        m = {a: b, b: a}
        return tuple(tuple(m.get(v, v) for v in row) for row in g)

    op.__name__ = f"swap_{a}_{b}"
    return op


def _keep_extreme(largest: bool) -> Callable[[Grid], Grid]:
    def op(g: Grid) -> Grid:
        objs = objects(g)
        if not objs:
            raise OperationError("no object to select")
        sizes = [o.size for o in objs]
        target = max(sizes) if largest else min(sizes)
        chosen = [o for o in objs if o.size == target]
        if len(chosen) != 1:
            raise OperationError("tied extreme size: selection is not unique")
        h, w = shape(g)
        o = chosen[0]
        return from_cells(h, w, ((r, c, o.color) for r, c in o.cells))

    op.__name__ = "keep_largest" if largest else "keep_smallest"
    return op


def _keep_color(color: int) -> Callable[[Grid], Grid]:
    def op(g: Grid) -> Grid:
        objs = [o for o in objects(g) if o.color == color]
        if len(objs) != 1:
            raise OperationError(f"expected exactly one object of colour {color}, found {len(objs)}")
        h, w = shape(g)
        return from_cells(h, w, ((r, c, color) for r, c in objs[0].cells))

    op.__name__ = f"keep_{color}"
    return op


def _shift(dr: int, dc: int, name: str) -> Callable[[Grid], Grid]:
    def op(g: Grid) -> Grid:
        h, w = shape(g)
        out = []
        for r in range(h):
            for c in range(w):
                v = g[r][c]
                if v:
                    nr, nc = r + dr, c + dc
                    if not (0 <= nr < h and 0 <= nc < w):
                        raise OperationError("shift would move a cell off the board")
                    out.append((nr, nc, v))
        if not out:
            raise OperationError("nothing to shift")
        return from_cells(h, w, out)

    op.__name__ = name
    return op


OPERATIONS: dict[str, Callable[[Grid], Grid]] = {
    "rotate_cw": rotate_cw,
    "rotate_ccw": rotate_ccw,
    "rotate_180": rotate_180,
    "mirror_lr": mirror_lr,
    "mirror_ud": mirror_ud,
    "swap_1_2": _swap(1, 2),
    "swap_3_4": _swap(3, 4),
    "keep_smallest": _keep_extreme(False),
    "keep_largest": _keep_extreme(True),
    "keep_1": _keep_color(1),
    "keep_2": _keep_color(2),
    "keep_3": _keep_color(3),
    "keep_4": _keep_color(4),
    "shift_up": _shift(-1, 0, "shift_up"),
    "shift_down": _shift(1, 0, "shift_down"),
    "shift_left": _shift(0, -1, "shift_left"),
    "shift_right": _shift(0, 1, "shift_right"),
}

# Short human descriptions in French (audience) and English (prompts / docs).
DESCRIPTIONS: dict[str, tuple[str, str]] = {
    "rotate_cw": ("rotation d'un quart de tour dans le sens horaire", "rotate the whole board 90° clockwise"),
    "rotate_ccw": (
        "rotation d'un quart de tour dans le sens antihoraire",
        "rotate the whole board 90° counter-clockwise",
    ),
    "rotate_180": ("demi-tour (180°)", "rotate the whole board 180°"),
    "mirror_lr": ("miroir gauche-droite", "reflect the whole board left to right"),
    "mirror_ud": ("miroir haut-bas", "reflect the whole board top to bottom"),
    "swap_1_2": ("échanger bleu et orange", "exchange colours 1 and 2"),
    "swap_3_4": ("échanger vert et violet", "exchange colours 3 and 4"),
    "keep_smallest": ("garder le plus petit objet", "keep only the unique smallest object, in place"),
    "keep_largest": ("garder le plus grand objet", "keep only the unique largest object, in place"),
    "keep_1": ("garder l'objet bleu", "keep only the object of colour 1, in place"),
    "keep_2": ("garder l'objet orange", "keep only the object of colour 2, in place"),
    "keep_3": ("garder l'objet vert", "keep only the object of colour 3, in place"),
    "keep_4": ("garder l'objet violet", "keep only the object of colour 4, in place"),
    "shift_up": ("décaler d'une case vers le haut", "move every cell one row up (never off the board)"),
    "shift_down": ("décaler d'une case vers le bas", "move every cell one row down (never off the board)"),
    "shift_left": (
        "décaler d'une case vers la gauche",
        "move every cell one column left (never off the board)",
    ),
    "shift_right": (
        "décaler d'une case vers la droite",
        "move every cell one column right (never off the board)",
    ),
}

# Operation kinds, used by generators to build non-redundant compositions.
KIND: dict[str, str] = {
    "rotate_cw": "geometry",
    "rotate_ccw": "geometry",
    "rotate_180": "geometry",
    "mirror_lr": "geometry",
    "mirror_ud": "geometry",
    "swap_1_2": "color",
    "swap_3_4": "color",
    "keep_smallest": "select",
    "keep_largest": "select",
    "keep_1": "select",
    "keep_2": "select",
    "keep_3": "select",
    "keep_4": "select",
    "shift_up": "move",
    "shift_down": "move",
    "shift_left": "move",
    "shift_right": "move",
}


# Predicates for conditional steps. Each returns a bool or raises OperationError.
def _largest_is(color: int) -> Callable[[Grid], bool]:
    def pred(g: Grid) -> bool:
        objs = objects(g)
        if not objs:
            raise OperationError("no object")
        m = max(o.size for o in objs)
        big = [o for o in objs if o.size == m]
        if len(big) != 1:
            raise OperationError("tied largest object")
        return big[0].color == color

    return pred


PREDICATES: dict[str, Callable[[Grid], bool]] = {
    "has_3": lambda g: any(v == 3 for row in g for v in row),
    "has_4": lambda g: any(v == 4 for row in g for v in row),
    "largest_is_1": _largest_is(1),
    "largest_is_2": _largest_is(2),
    "more_than_2_objects": lambda g: len(objects(g)) > 2,
}

PREDICATE_DESCRIPTIONS: dict[str, tuple[str, str]] = {
    "has_3": ("la grille contient du vert", "the board contains colour 3"),
    "has_4": ("la grille contient du violet", "the board contains colour 4"),
    "largest_is_1": ("le plus grand objet est bleu", "the unique largest object has colour 1"),
    "largest_is_2": ("le plus grand objet est orange", "the unique largest object has colour 2"),
    "more_than_2_objects": ("il y a plus de deux objets", "there are more than two objects"),
}
