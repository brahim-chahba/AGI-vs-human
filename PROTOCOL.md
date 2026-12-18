# Protocol

This document describes what the application measures, how it measures it, and what it cannot show. There are two separate evidence streams. **They are never pooled.**

| | « Classe en direct » | « Benchmark automatisé » |
|---|---|---|
| Tasks | 4 rounds / 6 questions from a frozen pack (rehearsal pack = appendix A fixtures, or a generated `live` split pack) | 100 tasks from a frozen manifest (`benchmark` split, held out from live packs) |
| Answer format | multiple choice (4 options, one may be « Informations insuffisantes ») | full output grid (exact reconstruction) or `insufficient_information` |
| Participants | students (pseudonyms) and the 3 AI systems on the same questions | the 3 AI systems only |
| Purpose | a classroom demonstration with descriptive statistics | matched comparison of the systems with uncertainty intervals |

## 1. Tasks

**Grid world.** Grids up to 10×10 with colours 0–4 (empty, blue, orange, green, purple). A deterministic engine of 17 operations (rotations, mirrors, colour swaps, object selection by size or colour, cropping, scaling, …) and 5 predicates for conditionals. Grids are immutable, and every operation has property tests (identity, inverses, corner cases, object connectivity, size ties, malformed input).

**Live packs.** The rehearsal pack reproduces the brief's appendix fixtures exactly; tests prove the known outputs. Each question has one correct option and three distractors, each produced by a real alternative rule. In round 03 the first stage is genuinely ambiguous: two incompatible rules fit the examples. That is checked by enumerating the candidate family, and it is why stage 1 is not scored. A new example in stage 2 removes the ambiguity, and stage 3 tests transfer to new colours and positions.

**Benchmark manifest** (`make benchmark-plan SEED=42 COUNT=100`):
- induction 30;
- composition 30 (10 two-step, 10 three-step, 10 conditional);
- ambiguity 20 (10 colour targets, 10 size targets), each with an initial query, a revision query after a disambiguating example, and a transfer query;
- distribution shift 20 (a reference query, then the same rule on 7×7 or 10×10 grids).

That gives **160 prediction records per system and 480 for three systems**. Every generator is seeded and validates each task against a finite candidate family: the rule is identifiable when it must be, and ambiguous only where intended. The manifest records seed, versions and a SHA-256 hash; loading verifies the hash, and the same seed and versions reproduce the same manifest. Benchmark tasks come from a split that live packs never use.

## 2. Input equivalence

All three systems receive **the same public payload** for a query, built by an explicit allowlist: the visible examples, the test input, the instruction and (live game only) the option grids. Nothing private enters a prompt: no program, expected grid, future clue, seed, solver answer, task identifier or class predictions. Leak tests assert this on the prompts actually sent.

| System | Model | Difference |
|---|---|---|
| Standard LLM | `STANDARD_MODEL` | direct answer, low output budget |
| Reasoning LLM | `REASONING_MODEL` + `REASONING_EFFORT` | reasoning enabled |
| Augmented Agent | **the same** reasoning model and settings | plus one tool, `verify_candidate` |

The tool is the only difference between Reasoning LLM and Augmented Agent, so the comparison between them isolates the effect of the verifier. For the revision query, each system also receives **its own** previous answer, never another system's.

## 3. The verifier tool (and its advantage)

`verify_candidate` runs a proposed program, written in the registered operation vocabulary only, on the **public** examples. It returns how many examples it reproduces. If all of them match, it also returns the program's output on the test input. It never executes model-generated code or expressions. It rejects unknown operations, excessive nesting and oversized arrays. It has no access to hidden answers.

Bounds: `MAX_TOOL_CALLS` per answer, `AGENT_TIME_LIMIT_SECONDS` in the live game, and the shared request and cost ceilings.

**Advantage to keep in mind:** the verifier shares the engine's operation vocabulary. A system that guesses the right program from that vocabulary gets an exact, guaranteed-consistent output. The tool therefore measures *hypothesis testing within a known DSL*, not open-ended reasoning. Report it that way.

## 4. Scoring

**Live game (game points, kept apart from research metrics).** Speed points are `round(1000 × (1 − 0.5 × t / T))` for a correct answer, and 0 otherwise. Q3a is unscored. Points serve the leaderboard only and never enter research metrics.

**Live research metrics** (review page, `/api/sessions/<id>/research`):
- per question: eligible, responses, correct, accuracy over responses **and** over eligible participants;
- median individual accuracy over the primary questions (q1, q2, q3c, q4), where missing counts as not correct;
- round 03: uncertainty recognition, change after the clue, matching the target rule after the clue, transfer success, drop-outs and mean confidence;
- AI comparison on the same questions, and the tool effect (wins / losses / ties).

These are descriptive statistics for one class, with no inference. They are marked as scientifically usable only when `AI_MODE=live`.

**Benchmark** (`app/benchmark/scoring.py`, checked against hand-calculated fixtures in the tests):
- primary metric: **exact match of the full grid** on each task's primary query;
- **fixed denominators**: a missing, late, invalid, refused or errored prediction counts as incorrect and is never dropped;
- 95 % **Wilson** intervals for proportions;
- breakdowns by family, composition depth and condition, and grid size (reference → shift);
- ambiguity: uncertainty recognition, false abstention (on answerable queries), revision and transfer;
- **paired** agent vs reasoning comparison on the same primary queries (wins, losses, ties) with an **exact two-sided sign test**;
- efficiency: median latency, model and tool calls, token usage and status counts. Cost is shown only when a dated price table was supplied; otherwise it is reported as N/A.
- Self-correction is reported as **N/A**: no second prediction with identical evidence exists, so it is not observable.

## 5. Sources and labels

Every AI record stores its source mode: `live`, `replay` or `simulation` (plus `human` for students). The label appears in the UI and in every export.
- **Simulation** is for rehearsal only and is excluded from scientific results everywhere.
- **Replay** serves genuine responses recorded for the exact same pack (hash-checked, identical request). It is labelled as recorded and is **not an additional independent observation**.
- A recording is never reused for a different puzzle. Without a matching recording the system is « Indisponible ». Nothing is silently simulated, and no other model is substituted.

## 6. Potential confounds

- **Format**: multiple choice in class versus full grids in the benchmark. Option distractors make the live task easier and different. Never compare a class percentage with a benchmark percentage.
- **Time pressure**: students have 20–30 s. Live AIs have `MODEL_TIMEOUT_SECONDS` / `AGENT_TIME_LIMIT_SECONDS`; the benchmark uses longer per-query limits. Late answers count as incorrect.
- **Social effects**: students see each other and the projector, and results are revealed between questions. Class answers are not independent.
- **Selection**: one class, volunteers, unequal participation. Drop-outs are reported.
- **Small N**: 4–6 live questions. Live conclusions are anecdotes, not estimates.
- **Model versions and provider drift**: model identifiers, settings and timestamps are stored with every record. Results hold for that version only.
- **DSL advantage** of the verifier (§3).
- **Prompt sensitivity**: one fixed prompt per system. Other prompts may give other results.

## 7. Privacy

- Students type a pseudonym only: no account, e-mail or real name is requested. The join screen says so.
- Exports carry pseudonyms (P01, P02, …), not typed names. They contain no IP addresses, cookies or credentials.
- Only the puzzle and its public evidence are sent to AI providers. Student answers are never sent.
- Classroom data is deleted automatically after `DATA_RETENTION_HOURS` (72 h by default). The presenter can delete a session at any time.
- Expected outputs appear only in authenticated presenter exports, and only after the game has ended.
- CSV exports neutralise spreadsheet formula injection: cells beginning with `= + - @`, tab or carriage return are prefixed with `'`.

## 8. Cost controls

- No AI call happens during installation, tests, CI, seed generation or first launch.
- Live calls require `AI_MODE=live` and configured keys. A live benchmark additionally requires `--confirm-spend`, which `make` asks for as a typed confirmation.
- `MAX_PROVIDER_REQUESTS` is a hard request ceiling. `MAX_RUN_COST` requires a dated price table and **refuses** an unpriced model rather than spending blindly.
- Every model call, with its usage, is persisted. A refresh or reconnect never triggers a second billable request, because AI jobs are unique per question, system and attempt.

## 9. Reproducibility

- Frozen manifests (seed, versions, hash) and frozen packs (hash), stored with every run and game.
- Each prediction is written in its own transaction. `resume` reuses the frozen manifest and skips committed records.
- Exports include model and provider, settings, source mode, run, task and phase IDs, timestamps, prompt hashes, token usage, timing, the tool trace and the failure reason.
- Replays are keyed by a hash of the exact request.

## 10. Limitations

- The class experiment is a demonstration, not a study: one group, a handful of questions, social influence and time pressure.
- The benchmark covers a synthetic grid DSL with 4 task families. It says nothing about other domains.
- Exact match is strict: a grid that is off by one cell scores 0.
- A single prompt and configuration per system. No repeated sampling, so variance across runs is not estimated.
- **Until a live benchmark has been run and exported, no AI accuracy number exists for this project.** The review page says so explicitly.
