"""Grid primitives.

A grid is an immutable rectangular matrix of small integers. 0 is empty; 1 blue,
2 orange, 3 green, 4 purple. Coordinates are zero-based in code (row, col).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

Grid = tuple[tuple[int, ...], ...]

PALETTE: dict[int, str] = {0: "empty", 1: "blue", 2: "orange", 3: "green", 4: "purple"}
PALETTE_FR: dict[int, str] = {0: "vide", 1: "bleu", 2: "orange", 3: "vert", 4: "violet"}
COLORS = (1, 2, 3, 4)
MIN_SIZE = 3
MAX_SIZE = 10


class GridError(ValueError):
    """Raised for malformed grids (not rectangular, bad values, bad size)."""


def to_grid(data: Sequence[Sequence[int]] | None) -> Grid:
    """Validate and freeze a nested list into a Grid."""
    if data is None or not isinstance(data, list | tuple) or len(data) == 0:
        raise GridError("grid must be a non-empty list of rows")
    if len(data) > MAX_SIZE:
        raise GridError("grid has too many rows")
    rows: list[tuple[int, ...]] = []
    width: int | None = None
    for row in data:
        if not isinstance(row, list | tuple) or len(row) == 0:
            raise GridError("each row must be a non-empty list")
        if width is None:
            width = len(row)
        if len(row) != width:
            raise GridError("grid is not rectangular")
        if width > MAX_SIZE:
            raise GridError("grid has too many columns")
        out_row = []
        for v in row:
            # bool is an int subclass: reject it explicitly.
            if isinstance(v, bool) or not isinstance(v, int) or v not in PALETTE:
                raise GridError(f"invalid cell value {v!r}")
            out_row.append(v)
        rows.append(tuple(out_row))
    return tuple(rows)


def to_list(g: Grid) -> list[list[int]]:
    return [list(r) for r in g]


def shape(g: Grid) -> tuple[int, int]:
    return len(g), len(g[0])


def empty(h: int, w: int | None = None) -> Grid:
    w = h if w is None else w
    return tuple(tuple(0 for _ in range(w)) for _ in range(h))


def from_cells(h: int, w: int, cells: Iterable[tuple[int, int, int]]) -> Grid:
    m = [[0] * w for _ in range(h)]
    for r, c, v in cells:
        m[r][c] = v
    return tuple(tuple(r) for r in m)


def cells(g: Grid) -> list[tuple[int, int, int]]:
    return [(r, c, v) for r, row in enumerate(g) for c, v in enumerate(row) if v]


def colors_present(g: Grid) -> set[int]:
    return {v for row in g for v in row if v}


def nonzero_count(g: Grid) -> int:
    return sum(1 for row in g for v in row if v)


@dataclass(frozen=True)
class Obj:
    """A maximal 4-connected component of one non-zero colour."""

    color: int
    cells: frozenset[tuple[int, int]]

    @property
    def size(self) -> int:
        return len(self.cells)


def objects(g: Grid) -> list[Obj]:
    """4-neighbour connected components per colour. Diagonal contact does not join."""
    h, w = shape(g)
    seen: set[tuple[int, int]] = set()
    out: list[Obj] = []
    for r in range(h):
        for c in range(w):
            v = g[r][c]
            if not v or (r, c) in seen:
                continue
            comp: set[tuple[int, int]] = set()
            stack = [(r, c)]
            seen.add((r, c))
            while stack:
                cr, cc = stack.pop()
                comp.add((cr, cc))
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nr, nc = cr + dr, cc + dc
                    if 0 <= nr < h and 0 <= nc < w and (nr, nc) not in seen and g[nr][nc] == v:
                        seen.add((nr, nc))
                        stack.append((nr, nc))
            out.append(Obj(v, frozenset(comp)))
    return out


def diff_cells(a: Grid, b: Grid) -> list[tuple[int, int]] | None:
    """Cells that differ, or None when the shapes differ."""
    if shape(a) != shape(b):
        return None
    return [(r, c) for r in range(len(a)) for c in range(len(a[0])) if a[r][c] != b[r][c]]


def canonical_json(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256(obj: object) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def render_text(g: Grid) -> str:
    return "\n".join(" ".join(str(v) for v in row) for row in g)
