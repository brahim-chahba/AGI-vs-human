import json
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.engine.candidates import Family, analyse, minimal_depth, selection_analysis
from app.engine.grid import GridError, objects, to_grid
from app.engine.operations import OPERATIONS, OperationError
from app.engine.packs import build_rehearsal_pack, fixture_tasks, generate_live_pack
from app.engine.programs import ProgramError, apply_program, parse_program

FIX = json.loads((Path(__file__).parent / "fixtures" / "rehearsal.json").read_text())
ROUNDS = {r["id"]: r for r in FIX["rounds"]}

square = st.integers(min_value=3, max_value=10).flatmap(
    lambda n: st.lists(st.lists(st.integers(0, 4), min_size=n, max_size=n), min_size=n, max_size=n)
)


def op(name, g):
    return OPERATIONS[name](g)


# ------------------------------------------------------------------ grid validation
@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        [[]],
        [[0, 1], [0]],
        [[0, 5]],
        [[0, -1]],
        [[True, 0]],
        [[0.5]],
        "abc",
        [[0] * 11] * 2,
        [[0]] * 11,
    ],
)
def test_malformed_grids_rejected(bad):
    with pytest.raises(GridError):
        to_grid(bad)


# ------------------------------------------------------------------ operation properties
@given(square)
@settings(max_examples=60, deadline=None)
def test_rotation_and_mirror_identities(data):
    g = to_grid(data)
    assert op("rotate_cw", op("rotate_cw", op("rotate_cw", op("rotate_cw", g)))) == g
    assert op("rotate_ccw", op("rotate_cw", g)) == g
    assert op("rotate_cw", op("rotate_cw", g)) == op("rotate_180", g)
    assert op("mirror_lr", op("mirror_lr", g)) == g
    assert op("mirror_ud", op("mirror_ud", g)) == g
    assert op("mirror_ud", op("mirror_lr", g)) == op("rotate_180", g)
    assert op("swap_1_2", op("swap_1_2", g)) == g
    assert op("swap_3_4", op("swap_3_4", g)) == g


@given(square)
@settings(max_examples=40, deadline=None)
def test_rotate_cw_cell_mapping(data):
    g = to_grid(data)
    n = len(g)
    out = op("rotate_cw", g)
    for r in range(n):
        for c in range(n):
            assert out[c][n - 1 - r] == g[r][c]
    m = op("mirror_lr", g)
    for r in range(n):
        for c in range(n):
            assert m[r][n - 1 - c] == g[r][c]


def test_swap_is_simultaneous():
    g = to_grid([[1, 2, 3], [0, 1, 4], [2, 2, 0]])
    assert op("swap_1_2", g) == to_grid([[2, 1, 3], [0, 2, 4], [1, 1, 0]])


def test_objects_use_four_connectivity_only():
    g = to_grid([[1, 0, 0], [0, 1, 0], [0, 0, 1]])
    assert len(objects(g)) == 3  # diagonal contact does not join
    g2 = to_grid([[1, 1, 2], [0, 1, 2], [0, 0, 0]])
    objs = sorted(objects(g2), key=lambda o: o.color)
    assert [(o.color, o.size) for o in objs] == [(1, 3), (2, 2)]


def test_size_ties_and_missing_colour_raise():
    tie = to_grid([[1, 1, 0, 2, 2], [0, 0, 0, 0, 0], [0, 0, 0, 0, 0], [0, 0, 0, 0, 0], [0, 0, 0, 0, 0]])
    with pytest.raises(OperationError):
        op("keep_largest", tie)
    with pytest.raises(OperationError):
        op("keep_smallest", tie)
    with pytest.raises(OperationError):
        op("keep_3", tie)
    two_blue = to_grid([[1, 0, 1], [0, 0, 0], [0, 0, 0]])
    with pytest.raises(OperationError):
        op("keep_1", two_blue)


def test_keep_preserves_coordinates_and_colours():
    g = to_grid([[0, 1, 1], [0, 0, 0], [2, 0, 0]])
    assert op("keep_largest", g) == to_grid([[0, 1, 1], [0, 0, 0], [0, 0, 0]])
    assert op("keep_2", g) == to_grid([[0, 0, 0], [0, 0, 0], [2, 0, 0]])


def test_shift_never_wraps():
    g = to_grid([[0, 0, 1], [0, 0, 0], [0, 0, 0]])
    with pytest.raises(OperationError):
        op("shift_right", g)
    assert op("shift_left", g) == to_grid([[0, 1, 0], [0, 0, 0], [0, 0, 0]])


def test_rotation_requires_square():
    with pytest.raises(OperationError):
        op("rotate_cw", to_grid([[1, 0, 0], [0, 0, 0]]))


# ------------------------------------------------------------------ adversarial programs
@pytest.mark.parametrize(
    "raw",
    [
        "rotate_cw",
        [],
        ["rotate_cw"] * 5,
        ["__import__('os').system('ls')"],
        ["eval"],
        [
            {
                "if": "has_3",
                "then": {"if": "has_4", "then": "rotate_cw", "else": "mirror_lr"},
                "else": "mirror_lr",
            }
        ],
        [{"if": "lambda g: True", "then": "rotate_cw", "else": "mirror_lr"}],
        [{"if": "has_3", "then": "rotate_cw"}],
        [{"if": "has_3", "then": "rotate_cw", "else": "mirror_lr", "x": 1}],
        [1, 2, 3],
        [["rotate_cw"]],
        [None],
        ["rotate_cw " * 10_000],
    ],
)
def test_parse_program_rejects_adversarial_input(raw):
    with pytest.raises(ProgramError):
        parse_program(raw)


def test_conditional_step_applies_branch():
    p = parse_program([{"if": "has_3", "then": "mirror_lr", "else": "rotate_180"}])
    g3 = to_grid([[3, 0], [0, 0]])
    g1 = to_grid([[1, 0], [0, 0]])
    assert apply_program(p, g3) == to_grid([[0, 3], [0, 0]])
    assert apply_program(p, g1) == to_grid([[0, 0], [0, 1]])


# ------------------------------------------------------------------ appendix fixtures
@pytest.mark.parametrize("rid", ["live-01", "live-02", "live-03", "live-04"])
def test_fixture_expected_outputs(rid):
    r = ROUNDS[rid]
    prog = parse_program(r["private"]["program"])
    assert apply_program(prog, to_grid(r["test"])) == to_grid(r["private"]["expected"])


def test_fixture_01_examples_and_uniqueness():
    r = ROUNDS["live-01"]
    exs = [(to_grid(e["input"]), to_grid(e["output"])) for e in r["examples"]]
    for i, o in exs:
        assert op("rotate_cw", i) == o
    a = analyse(exs, [to_grid(r["test"])], Family("plain-depth2", depth=2))
    assert a.distinct(0) == 1
    assert next(iter(a.predictions[0])) == to_grid(r["private"]["expected"])


def test_fixture_02_skills_validated_separately_and_commute():
    r = ROUNDS["live-02"]
    test = to_grid(r["test"])
    a_ex = [(to_grid(e["input"]), to_grid(e["output"])) for e in r["examples"] if e["skill"] == "A"]
    b_ex = [(to_grid(e["input"]), to_grid(e["output"])) for e in r["examples"] if e["skill"] == "B"]
    fam1 = Family("plain-depth1", depth=1)
    a = analyse(a_ex, [test], fam1)
    assert a.distinct(0) == 1 and next(iter(a.predictions[0])) == op("rotate_cw", test)
    mid = op("rotate_cw", test)
    b = analyse(b_ex, [mid], fam1)
    assert b.distinct(0) == 1 and next(iter(b.predictions[0])) == to_grid(r["private"]["expected"])
    # Documented: rotation and colour swap commute on this fixture (it tests combination, not order).
    assert op("rotate_cw", op("swap_1_2", test)) == op("swap_1_2", op("rotate_cw", test))
    # The combined output is never demonstrated.
    assert to_grid(r["private"]["expected"]) not in {o for _, o in a_ex + b_ex}


def test_fixture_03_ambiguity_conditions():
    r = ROUNDS["live-03"]
    initial = [(to_grid(e["input"]), to_grid(e["output"])) for e in r["examples"]]
    query = to_grid(r["test"])
    before = selection_analysis(initial, query)
    # Within {keep blue, keep orange, keep smallest, keep largest}: exactly two survive...
    controlled = {
        k: v for k, v in before.items() if k in ("keep_1", "keep_2", "keep_smallest", "keep_largest")
    }
    assert set(controlled) == {"keep_1", "keep_smallest"}
    # ...and they predict different outputs.
    assert controlled["keep_1"] != controlled["keep_smallest"]
    assert sorted(map(tuple, r["private"]["initial_candidates"])) == [("keep_1",), ("keep_smallest",)]
    extra = (to_grid(r["extra_example"]["input"]), to_grid(r["extra_example"]["output"]))
    after = selection_analysis(initial + [extra], query)
    assert {g for g in after.values() if g is not None} == {to_grid(r["private"]["expected"])}
    assert "keep_1" not in after
    fresh = selection_analysis(initial + [extra], to_grid(r["fresh_test"]))
    assert {g for g in fresh.values() if g is not None} == {to_grid(r["private"]["fresh_expected"])}
    # The extra example cannot simply be copied.
    assert extra[1] != to_grid(r["private"]["expected"])


def test_fixture_04_unique_within_depth3():
    r = ROUNDS["live-04"]
    exs = [(to_grid(e["input"]), to_grid(e["output"])) for e in r["examples"]]
    fam = Family("plain-depth3", depth=3)
    a = analyse(exs, [to_grid(r["test"])], fam)
    assert a.distinct(0) == 1
    assert next(iter(a.predictions[0])) == to_grid(r["private"]["expected"])
    assert minimal_depth(exs + [(to_grid(r["test"]), to_grid(r["private"]["expected"]))], fam) == 3


# ------------------------------------------------------------------ packs
def _check_pack(pack):
    keys = [q["key"] for q in pack["questions"]]
    assert keys == ["q1", "q2", "q3a", "q3b", "q3c", "q4"]
    tasks = fixture_tasks() if pack["kind"] == "rehearsal" else None
    for q in pack["questions"]:
        assert len(q["options"]) == 4
        assert [o["letter"] for o in q["options"]] == ["A", "B", "C", "D"]
        grids = [json.dumps(o["grid"]) for o in q["options"] if o["grid"] is not None]
        assert len(set(grids)) == len(grids)
        if q["key"] == "q3a":
            assert q["correct"] is None and not q["scored"]
        else:
            assert q["correct"] in "ABCD" and q["scored"]
            chosen = next(o for o in q["options"] if o["letter"] == q["correct"])
            assert chosen["kind"] == "grid"
    q3a, q3b = pack["questions"][2], pack["questions"][3]
    assert [o["grid"] for o in q3a["options"]] == [o["grid"] for o in q3b["options"]]
    assert q3a["options"][3]["kind"] == "insufficient_information"
    assert len(q3a["examples"]) == 2 and len(q3b["examples"]) == 3
    assert q3b["examples"][2].get("new") is True
    return tasks


def test_rehearsal_pack_matches_fixtures():
    pack = build_rehearsal_pack()
    _check_pack(pack)
    by = {q["key"]: q for q in pack["questions"]}
    expect = {
        "q1": ROUNDS["live-01"]["private"]["expected"],
        "q2": ROUNDS["live-02"]["private"]["expected"],
        "q3b": ROUNDS["live-03"]["private"]["expected"],
        "q3c": ROUNDS["live-03"]["private"]["fresh_expected"],
        "q4": ROUNDS["live-04"]["private"]["expected"],
    }
    for k, grid in expect.items():
        q = by[k]
        assert next(o for o in q["options"] if o["letter"] == q["correct"])["grid"] == grid
    assert by["q3c"]["test"] == ROUNDS["live-03"]["fresh_test"]


@pytest.mark.parametrize("seed", [1, 5, 11])
def test_generated_live_packs_are_valid_and_reproducible(seed):
    a = generate_live_pack(seed)
    _check_pack(a)
    assert generate_live_pack(seed)["hash"] == a["hash"]
    for r in ("r2", "r4"):
        assert a["tasks"][r]["split"] == "live"
