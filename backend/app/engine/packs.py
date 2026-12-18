"""Live question packs (server-only).

A pack is six multiple-choice questions over four rounds:
  q1 (r1), q2 (r2), q3a/q3b/q3c (r3 initial/revision/transfer), q4 (r4).
The pack JSON holds private fields (correct letter, option programs, rule
explanations). Public payloads are built in app.sessions.views from allowlists.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .candidates import Family, analyse, selection_analysis
from .generators import (
    GenerationError,
    combination_split,
    gen_ambiguity,
    gen_composition,
    gen_induction,
    pick_programs,
    rng_for,
)
from .grid import Grid, sha256, to_grid, to_list
from .operations import KIND, OPERATIONS, OperationError
from .programs import Program, apply_program, describe_program, parse_program, program_to_json
from .tasks import ENGINE_VERSION, Example, Query, Task

LETTERS = ("A", "B", "C", "D")
FIXTURE_PATH = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "rehearsal.json"

PROMPTS = {
    "q1": "Découvrez la règle à partir des exemples. Choisissez le résultat correct.",
    "q2": "Vous connaissez maintenant deux opérations. Appliquez A, puis B, sur la nouvelle grille.",
    "q3a": "Plusieurs règles sont-elles encore possibles ? Choisissez une réponse et indiquez votre confiance.",
    "q3b": "Un nouvel exemple apparaît. Gardez-vous votre première hypothèse ?",
    "q3c": "La même règle fonctionne-t-elle avec d’autres couleurs et d’autres positions ?",
    "q4": "Découvrez la règle à partir des exemples. Choisissez le résultat correct.",
}
DISCUSSION = {
    "q4": "Sur quelles grilles le vérificateur a-t-il aidé le modèle ? Sur lesquelles l’a-t-il induit en erreur ?",
    "final": "Ces résultats concernent les problèmes que nous avons testés. "
    "Que faudrait-il encore vérifier pour généraliser cette conclusion ?",
}
ROUNDS = {
    "r1": "01 · Abstract Reasoning",
    "r2": "02 · Compositional Generalization",
    "r3": "03 · The Ambiguity Trap",
    "r4": "04 · Augmented Intelligence",
}
QUESTION_ROUND = {"q1": "r1", "q2": "r2", "q3a": "r3", "q3b": "r3", "q3c": "r3", "q4": "r4"}
QUESTION_PHASE = {
    "q1": "main",
    "q2": "main",
    "q3a": "initial",
    "q3b": "revision",
    "q3c": "transfer",
    "q4": "main",
}
PHASE_LABEL = {
    "initial": "Hypothèse initiale",
    "revision": "Nouvel indice",
    "transfer": "Test inédit",
    "main": "",
}
DEFAULT_WINDOWS = {"q1": 30, "q2": 30, "q3a": 25, "q3b": 20, "q3c": 20, "q4": 30}
INSUFFICIENT = "insufficient_information"
INSUFFICIENT_LABEL = "Informations insuffisantes"


class PackError(RuntimeError):
    pass


# ---------------------------------------------------------------- helpers
def _apply_opt(program: list[Any], g: Grid) -> Grid:
    if not program:
        return g  # identity option: "unchanged"
    return apply_program(parse_program(program, max_length=8), g)


def _steps(program: Program, g: Grid) -> list[dict[str, Any]]:
    out = [{"label": "Grille de test", "grid": to_list(g)}]
    for s in program:
        g = apply_program((s,), g)
        out.append({"label": describe_program((s,), "fr"), "grid": to_list(g)})
    return out


def _label(program: list[Any]) -> str:
    if not program:
        return "inchangée (garder tout)"
    return describe_program(parse_program(program, max_length=8), "fr")


def _question(
    key: str,
    task: Task,
    query_key: str,
    option_programs: list[list[Any]],
    correct_program: list[Any] | None,
    order_rng: random.Random,
    include_insufficient: bool = False,
    fixed_order: list[int] | None = None,
) -> dict[str, Any]:
    q = task.query(query_key)
    grids = [_apply_opt(p, q.input) for p in option_programs]
    if len(set(grids)) != len(grids):
        raise PackError(f"{key}: option grids are not distinct")
    if q.input in grids and [] not in option_programs:
        raise PackError(f"{key}: an option equals the unchanged test grid")
    opts: list[dict[str, Any]] = [
        {"kind": "grid", "grid": to_list(g), "program": p, "label": _label(p)}
        for g, p in zip(grids, option_programs, strict=True)
    ]
    order = fixed_order if fixed_order is not None else list(range(len(opts)))
    if fixed_order is None:
        order_rng.shuffle(order)
    opts = [opts[i] for i in order]
    if include_insufficient:
        opts.append({"kind": INSUFFICIENT, "grid": None, "program": None, "label": INSUFFICIENT_LABEL})
    if len(opts) != 4:
        raise PackError(f"{key}: need exactly 4 options")
    correct = None
    if correct_program is not None:
        expected = q.expected
        assert expected is not None
        matches = [i for i, o in enumerate(opts) if o["kind"] == "grid" and to_grid(o["grid"]) == expected]
        if len(matches) != 1:
            raise PackError(f"{key}: expected grid must be exactly one option")
        correct = LETTERS[matches[0]]
    for letter, o in zip(LETTERS, opts, strict=True):
        o["letter"] = letter
    examples = []
    for i in q.visible:
        e = task.examples[i]
        item: dict[str, Any] = {"input": to_list(e.input), "output": to_list(e.output)}
        if e.skill:
            item["skill"] = e.skill
        if key == "q3b" and i == 2:
            item["new"] = True
        examples.append(item)
    reveal: dict[str, Any] = {"rule": describe_program(task.program, "fr")}
    if q.expected is not None and key != "q3a":
        reveal["steps"] = _steps(task.program, q.input)
    return {
        "key": key,
        "round_id": QUESTION_ROUND[key],
        "phase_id": QUESTION_PHASE[key],
        "round_label": ROUNDS[QUESTION_ROUND[key]],
        "phase_label": PHASE_LABEL[QUESTION_PHASE[key]],
        "instruction": PROMPTS[key],
        "instruction_en": task.instruction_en,
        "examples": examples,
        "test": to_list(q.input),
        "options": opts,
        "correct": correct,
        "scored": key != "q3a",
        "confidence": key in ("q3a", "q3b"),
        "window_s": DEFAULT_WINDOWS[key],
        "reveal": reveal,
        "_order": order,
        "task_id": task.id,
        "query_key": query_key,
    }


def _finish(pack: dict[str, Any]) -> dict[str, Any]:
    for q in pack["questions"]:
        q.pop("_order", None)
    pack["discussion"] = DISCUSSION
    pack["rounds"] = ROUNDS
    pack["engine_version"] = ENGINE_VERSION
    pack["hash"] = sha256({"questions": pack["questions"]})
    return pack


# ---------------------------------------------------------------- rehearsal pack (appendix fixtures)
def fixture_tasks(path: Path = FIXTURE_PATH) -> dict[str, Task]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rounds = {r["id"]: r for r in data["rounds"]}
    tasks: dict[str, Task] = {}
    r1 = rounds["live-01"]
    tasks["r1"] = Task(
        id="live-01",
        family="induction",
        subtype="single",
        condition=None,
        split="rehearsal",
        program=parse_program(r1["private"]["program"]),
        examples=[Example(to_grid(e["input"]), to_grid(e["output"])) for e in r1["examples"]],
        queries=[
            Query("test", to_grid(r1["test"]), to_grid(r1["private"]["expected"]), [0, 1], primary=True)
        ],
        instruction_en="Infer the transformation from the examples and apply it to the test input.",
        instruction_fr=PROMPTS["q1"],
    )
    r2 = rounds["live-02"]
    tasks["r2"] = Task(
        id="live-02",
        family="composition",
        subtype="two_step",
        condition="recombine_skills",
        split="rehearsal",
        program=parse_program(r2["private"]["program"]),
        examples=[Example(to_grid(e["input"]), to_grid(e["output"]), e["skill"]) for e in r2["examples"]],
        queries=[
            Query("test", to_grid(r2["test"]), to_grid(r2["private"]["expected"]), [0, 1], primary=True)
        ],
        instruction_en="Skill A and skill B are demonstrated separately. Apply A, then B, to the test input.",
        instruction_fr=r2.get("instruction", PROMPTS["q2"]),
    )
    r3 = rounds["live-03"]
    ex3 = [Example(to_grid(e["input"]), to_grid(e["output"])) for e in r3["examples"]]
    ex3.append(Example(to_grid(r3["extra_example"]["input"]), to_grid(r3["extra_example"]["output"])))
    t3 = to_grid(r3["test"])
    tasks["r3"] = Task(
        id="live-03",
        family="ambiguity",
        subtype="size_target",
        condition=None,
        split="rehearsal",
        program=parse_program(r3["private"]["program"]),
        examples=ex3,
        queries=[
            Query("initial", t3, None, [0, 1], intended_status=INSUFFICIENT),
            Query("revision", t3, to_grid(r3["private"]["expected"]), [0, 1, 2], revises="initial"),
            Query(
                "transfer",
                to_grid(r3["fresh_test"]),
                to_grid(r3["private"]["fresh_expected"]),
                [0, 1, 2],
                primary=True,
            ),
        ],
        instruction_en="Infer the rule from the examples and apply it to the test input. If the evidence "
        "supports conflicting outputs, you may answer insufficient_information.",
        instruction_fr=PROMPTS["q3a"],
        meta={"initial_candidates": r3["private"]["initial_candidates"]},
    )
    r4 = rounds["live-04"]
    tasks["r4"] = Task(
        id="live-04",
        family="composition",
        subtype="three_step",
        condition="infer_composed",
        split="rehearsal",
        program=parse_program(r4["private"]["program"]),
        examples=[Example(to_grid(e["input"]), to_grid(e["output"])) for e in r4["examples"]],
        queries=[
            Query("test", to_grid(r4["test"]), to_grid(r4["private"]["expected"]), [0, 1], primary=True)
        ],
        instruction_en="Infer the transformation from the examples and apply it to the test input.",
        instruction_fr=PROMPTS["q4"],
    )
    return tasks


def build_rehearsal_pack(seed: int = 7) -> dict[str, Any]:
    tasks = fixture_tasks()
    rng = rng_for("rehearsal-options", seed)
    qs = [
        _question(
            "q1",
            tasks["r1"],
            "test",
            [["rotate_cw"], ["rotate_ccw"], ["mirror_lr"], ["rotate_180"]],
            ["rotate_cw"],
            rng,
        ),
        _question(
            "q2",
            tasks["r2"],
            "test",
            [["rotate_cw", "swap_1_2"], ["rotate_cw"], ["swap_1_2"], ["swap_1_2", "mirror_lr"]],
            ["rotate_cw", "swap_1_2"],
            rng,
        ),
    ]
    q3a = _question(
        "q3a", tasks["r3"], "initial", [["keep_1"], ["keep_2"], []], None, rng, include_insufficient=True
    )
    qs.append(q3a)
    qs.append(
        _question(
            "q3b",
            tasks["r3"],
            "revision",
            [["keep_1"], ["keep_2"], []],
            ["keep_2"],
            rng,
            include_insufficient=True,
            fixed_order=q3a["_order"],
        )
    )
    qs.append(
        _question(
            "q3c",
            tasks["r3"],
            "transfer",
            [["keep_3"], ["keep_4"], [], ["keep_3", "mirror_lr"]],
            ["keep_3"],
            rng,
        )
    )
    qs.append(
        _question(
            "q4",
            tasks["r4"],
            "test",
            [
                ["keep_largest", "mirror_lr", "swap_1_2"],
                ["keep_largest", "mirror_lr"],
                ["keep_largest", "swap_1_2"],
                ["keep_smallest", "mirror_lr", "swap_1_2"],
            ],
            ["keep_largest", "mirror_lr", "swap_1_2"],
            rng,
        )
    )
    pack = {
        "id": "rehearsal-v1",
        "kind": "rehearsal",
        "title": "Pack de répétition (annexe A)",
        "seed": seed,
        "questions": qs,
        "tasks": {k: t.to_json() for k, t in tasks.items()},
    }
    return _finish(pack)


# ---------------------------------------------------------------- generated live pack
def near_miss_programs(program: Program) -> list[list[Any]]:
    """Plausible wrong programs: drop a step, replace a step by a sibling, reverse the order."""
    prog = program_to_json(program)
    out: list[list[Any]] = []
    if len(prog) > 1:
        for i in range(len(prog)):
            out.append(prog[:i] + prog[i + 1 :])
        out.append(list(reversed(prog)))
    for i, s in enumerate(prog):
        if not isinstance(s, str):
            continue
        siblings = [o for o in OPERATIONS if KIND[o] == KIND[s] and o != s]
        for o in siblings:
            out.append(prog[:i] + [o] + prog[i + 1 :])
    return out


def generic_options(task: Task, query_key: str, rng: random.Random) -> list[list[Any]]:
    q = task.query(query_key)
    assert q.expected is not None
    seen = {q.expected, q.input}
    chosen: list[list[Any]] = []
    cands = near_miss_programs(task.program)
    drops = [c for c in cands if len(c) < len(task.program)]
    others = [c for c in cands if c not in drops]
    rng.shuffle(drops)
    rng.shuffle(others)
    for c in drops[:1] + others + drops[1:]:
        if len(chosen) == 3:
            break
        try:
            g = _apply_opt(c, q.input)
        except OperationError:
            continue
        if g in seen or not any(v for row in g for v in row):
            continue
        seen.add(g)
        chosen.append(c)
    if len(chosen) < 3:
        raise PackError(f"{task.id}: not enough distinct distractors")
    return [program_to_json(task.program)] + chosen


def generate_live_pack(seed: int) -> dict[str, Any]:
    rng = rng_for("live-pack", seed)
    geometry = ["rotate_cw", "rotate_ccw", "rotate_180", "mirror_ud"]
    tasks: dict[str, Task] = {}
    for attempt in range(20):
        try:
            op = geometry[(seed + attempt) % len(geometry)]
            tasks["r1"] = gen_induction(seed, 100 + attempt, op, split="live", n_demos=2)
            p2 = [p for p in pick_programs(rng, 2, "live", 6) if all(KIND[o] != "move" for o in p)]
            tasks["r2"] = gen_composition(
                seed, 200 + attempt, p2[attempt % len(p2)], "recombine_skills", split="live"
            )
            targets = ["keep_smallest", "keep_largest", "keep_1", "keep_2", "keep_3", "keep_4"]
            tasks["r3"] = gen_ambiguity(
                seed, 300 + attempt, targets[(seed + attempt) % len(targets)], split="live"
            )
            p3 = [p for p in pick_programs(rng, 3, "live", 6) if all(KIND[o] != "move" for o in p)]
            tasks["r4"] = gen_composition(
                seed, 400 + attempt, p3[attempt % len(p3)], "infer_composed", split="live"
            )
            assert combination_split(tuple(map(str, tasks["r2"].program))) == "live"
            return _questions_for_generated(seed, tasks, rng)
        except (GenerationError, PackError, IndexError):
            continue
    raise PackError("could not generate a valid live pack")


def _questions_for_generated(seed: int, tasks: dict[str, Task], rng: random.Random) -> dict[str, Any]:
    qs = [
        _question(
            "q1",
            tasks["r1"],
            "test",
            generic_options(tasks["r1"], "test", rng),
            program_to_json(tasks["r1"].program),
            rng,
        ),
        _question(
            "q2",
            tasks["r2"],
            "test",
            generic_options(tasks["r2"], "test", rng),
            program_to_json(tasks["r2"].program),
            rng,
        ),
    ]
    t3 = tasks["r3"]
    target = program_to_json(t3.program)
    confound = t3.meta["confound"]
    q3_opts = [[confound], target, []]
    q3a = _question("q3a", t3, "initial", q3_opts, None, rng, include_insufficient=True)
    qs.append(q3a)
    qs.append(
        _question(
            "q3b", t3, "revision", q3_opts, target, rng, include_insufficient=True, fixed_order=q3a["_order"]
        )
    )
    fresh = t3.query("transfer")
    alts = selection_analysis([], fresh.input)  # empty example set: every applicable rule
    cand: list[list[Any]] = []
    seen = {fresh.expected, fresh.input}
    for name in ("keep_smallest", "keep_largest", "keep_1", "keep_2", "keep_3", "keep_4"):
        g = alts.get(name)
        if g is not None and g not in seen:
            seen.add(g)
            cand.append([name])
    for extra in (target + ["mirror_lr"], target + ["mirror_ud"], target + ["rotate_180"]):
        try:
            g = _apply_opt(extra, fresh.input)
        except OperationError:
            continue
        if g not in seen:
            seen.add(g)
            cand.append(extra)
    q3c_opts = [target, cand[0], [], cand[1]] if len(cand) >= 2 else None
    if q3c_opts is None:
        raise PackError("transfer distractors")
    qs.append(_question("q3c", t3, "transfer", q3c_opts, target, rng))
    qs.append(
        _question(
            "q4",
            tasks["r4"],
            "test",
            generic_options(tasks["r4"], "test", rng),
            program_to_json(tasks["r4"].program),
            rng,
        )
    )
    # Re-validate inductive uniqueness of q1 on the shown examples.
    t1 = tasks["r1"]
    a = analyse(
        [(e.input, e.output) for e in t1.examples], [t1.queries[0].input], Family("plain-depth2", depth=2)
    )
    if a.distinct(0) != 1:
        raise PackError("q1 not uniquely determined")
    pack = {
        "id": f"generated-{seed}",
        "kind": "generated",
        "title": f"Pack généré (graine {seed})",
        "seed": seed,
        "questions": qs,
        "tasks": {k: t.to_json() for k, t in tasks.items()},
    }
    return _finish(pack)


def load_pack(pack_id: str) -> dict[str, Any]:
    if pack_id == "rehearsal-v1":
        return build_rehearsal_pack()
    if pack_id.startswith("generated-"):
        return generate_live_pack(int(pack_id.split("-", 1)[1]))
    raise PackError(f"unknown pack {pack_id}")
