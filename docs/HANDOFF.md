# Handoff report: 2026-12-18

What was built, what was verified (and how), what was not, and what remains before a real class. Nothing below claims a check that was not actually run.

## Start

```bash
cd showcase
make setup            # deps + .env (random SESSION_SECRET, AI_MODE=simulation, no key) + migrations
make host-password    # optional; otherwise a one-time password is printed by the server
make start            # http://127.0.0.1:4200  (HOST=0.0.0.0 for classroom Wi-Fi)
```

| Route | Who | What |
|---|---|---|
| `/host` | presenter | login, readiness, pack and mode, create or resume a game |
| `/host/<gameId>` | presenter (projected) | the game screen: Space = next, L = lock, F = full screen, P = panel, C = cue, R = agent trace, M = mute |
| `/show/<CODE>` | optional second screen | read-only projector |
| `/` | students | QR or code → pseudonym → A/B/C/D |
| `/host/review/<gameId>` | presenter | « Classe en direct » and « Benchmark automatisé », exports, delete |
| `/results` | public | published aggregates |

## Verified here (passed)

Environment: Linux (WSL2), Python 3.11, Node 22, system Chromium, SQLite on local disk, PostgreSQL 16.2 binaries from the `pgserver` wheel.

| Check | Result |
|---|---|
| `make setup` from no `.env` and no DB | passed: `.env` created with mode 600, DB at Alembic head |
| `make test`: ruff, ruff format, mypy (45 files), tsc, pytest, vitest, production build | passed (exit 0) on the final code |
| Backend pytest | 108 passed and 2 skipped; frontend vitest 5 passed. The skips are the PostgreSQL tests, which need `TEST_DATABASE_URL` and passed separately (next row) |
| PostgreSQL 16.2 (`tests/test_postgres.py`) | 2 passed (final code): migrations from empty (twice, idempotent), a full 6-question game with 3 players, duplicate answers refused by constraint, 18 human + 18 AI answers stored |
| Benchmark on PostgreSQL | dry-run 480/480 records, export (JSON, predictions CSV, summary CSV, manifest) |
| Anthropic adapter through the official `anthropic` SDK (2.22) against a local fake Messages API (`tests/test_anthropic.py`) | 6 passed: request shape (model, max_tokens, adaptive thinking, effort, tools), tool_use → tool_result loop, signed thinking blocks passed back unchanged, thinking text never persisted, refusal and 429 reported as provider errors (no substitute), free readiness probe, and a full live game with the agent on this adapter |
| **Real provider: one full live classroom game against SubQ** (`subq-savant-1.4`, OpenAI-compatible, `https://api.subq.ai/v1`), real question windows, opt-in `LIVE_PROVIDER_TEST=1 uv run pytest -s tests/test_live_real_provider.py`, 2026-12-18 | passed: 19 billable requests (cap 200), 19,710 input and 10,974 output tokens on the 15 calls that completed; the report is in `data/live-runs/` (local, not committed). Results in the table below |
| Projector at 1920×1080 (`E2E_PROJECTOR=1920x1080 ./scripts/e2e.sh`) | full classroom journey passed twice; screenshots reviewed (question, agent trace, Humans vs IA) |
| Playwright e2e (`make e2e`, system Chromium) | 2 passed: full class (1366×768 projector + 3 phone contexts, QR, answers, results, round 03, agent trace, podium, review pages) and phone refresh (same player, answer kept) |
| Load: 50 simulated participants (`make load`) | passed: 300/300 answers acknowledged, 0 errors, median ack 77 ms, p95 400 ms (final code; an earlier run measured 387 / 540 ms), **AI jobs = 18 regardless of class size**. Conditions: server in its own process, 50 Socket.IO clients in one test process, SQLite, development workstation (not a cloud instance) |
| Prompt and leak tests | passed: prompts sent to a local fake OpenAI-compatible server contain no private fields, and no answer or future clue appears in projector or phone payloads before the reveal |
| Provider failures (timeout, 429, 500, invalid JSON, partial, bad tool, budget, replay hash mismatch, missing key) | passed against the local fake provider: the lesson continues |
| Record → replay round trip | passed: a recording made against the fake provider is served only for the identical pack and request |
| Offline rehearsal (`make rehearsal`) | passed: one 22 KB HTML file, opened with **all network requests blocked**; answers hidden until « Révéler » |
| Production runtime without dev dependencies (the Dockerfile's `uv sync --no-dev`) | passed: refuses to start without secrets; with them, serves health, SPA and security headers; `Secure`/`HttpOnly`/`SameSite=Strict` cookies; foreign-origin POSTs return 403 |
| Dockerfile replayed without a container (`make image-smoke`, `scripts/image-smoke.sh`) | passed, with SQLite and with PostgreSQL 16 as in docker-compose: the build context filtered by `.dockerignore` (182 files, no `.env`/`data`/`node_modules`) is enough for `npm ci` + build and `uv sync --frozen --no-dev --no-install-project`; the image's env, layout and CMD start the app with the code read-only and only the data directory writable; Alembic migrated PostgreSQL to 0002; the HEALTHCHECK command, SPA, `/api/ready` and host login pass. Not covered: the base images, uv 0.8 and the image build itself |
| `npm audit --omit=dev` | 0 vulnerabilities |

### Defects found by these checks and fixed

- `players.id` VARCHAR(36) was too short for AI ids on PostgreSQL. SQLite hides this. Fixed with migration `0002`, plus a test that upgrading a populated database keeps its answers.
- A torn read: a view taken mid-transition paired the new state with the old revision, so the presenter's next key press was rejected as stale (seen as a flaky test and an e2e failure). Views are now built under the game lock.
- SQLite write contention under a 50-answer burst: answers now go through an in-process write queue. The load test now runs the server in its own process, as deployed.
- Login, join and answer POSTs now also reject foreign origins.
- The projector could stay on a stale screen (seen at 1920×1080: still showing the leaderboard during the podium) because each screen change waited for the previous exit animation. Screens now crossfade.
- The Anthropic SDK was imported lazily inside the first request, so the import counted against the question's answer window (93 s on this slow disk, which made the agent time out). It is now imported when the provider is built and preloaded at server startup.

### Live game against SubQ, 2026-12-18 (one run, measured)

All three contestants used `subq-savant-1.4`. SubQ does not allow thinking to be disabled ("Thinking cannot be disabled for this model") and the Snap models do not accept chat requests, so **Standard LLM also reasons** (provider default effort), Reasoning LLM uses `reasoning_effort=high`, and the agent uses the Reasoning settings plus the verifier tool. The contrast measured is default effort versus high effort, not "no reasoning versus reasoning". Model timeout: 25 s.

| Question (correct) | Standard LLM | Reasoning LLM | Augmented Agent |
|---|---|---|---|
| q1 (D) | D, 10.4 s | D, 15.3 s | timed out (25 s) |
| q2 (D) | D, 20.3 s | D, 20.0 s | D, 19.1 s, 1 verifier call |
| q3a (unscored; D = insufficient information) | D, "uncertain", 9.9 s | timed out | B, confidence 99, 8.2 s |
| q3b (B) | B, 11.6 s | B, 7.3 s | B, 8.4 s |
| q3c (D) | D, 12.6 s | D, 7.6 s | D, 11.0 s |
| q4 (B) | B, 24.6 s | timed out | timed out |

One run with one sample per cell: these are game outcomes, not a benchmark measurement. Four of 18 jobs timed out at 25 s with `high` effort; to make high-effort answers fit the 20–30 s windows, either lower `REASONING_EFFORT` (changes the condition) or accept "Délai dépassé" as the honest result. Tokens of the timed-out calls are not reported by the provider and are not counted.

### Live games with presets, 2026-12-18 (one run each, measured)

| Run | Standard LLM | Reasoning LLM + Agent | AI answers in time |
|---|---|---|---|
| `main` (Groq `qwen/qwen3.8-27b`, reasoning off; SubQ `subq-savant-1.4`), model timeout 25 s | ~1 s per answer, correct on q4 only | SubQ, correct on q1, q3b, q3c | 14/18 (4 timeouts on q2, q4) |
| `groq` (Groq for all; Reasoning/Agent `openai/gpt-oss-120b`, medium) | same | 3–9 s, correct when answered | 12/18 (5 × HTTP 429 free-tier token limit, 1 × HTTP 400) |
| `main`, model timeout 40 s | same | correct on q1, q2, q3b, q3c; q3a flagged insufficient | 16/18 (q4 reasoning late at 30.5 s; q4 agent cancelled when the test advanced) |

`main` with `MODEL_TIMEOUT_SECONDS=40` is the configured default. Public access verified through a Cloudflare quick tunnel: readiness `publicUrlOk: true`, player page, Socket.IO handshake, foreign-origin login refused (403).

## Not run here (cannot be claimed)

- **Docker**: there is no Docker daemon here, and a rootless Podman build attempt was blocked by this environment's permission policy. The `Dockerfile` and `docker-compose.yml` have not been built or started. Its steps were replayed without a container on the filtered build context (row above), with SQLite and PostgreSQL. The CI `docker` job builds the image and health-checks it once the repository is pushed.
- **CI**: `.github/workflows/ci.yml` has not run; the code has not been pushed (target repository: github.com/brahim-chahba/AGI-vs-human, no credentials in this environment).
- **Real AI providers**: one live game against SubQ was played (above). **No replay was recorded and no benchmark was measured**; the « Benchmark automatisé » tab says so. Other providers were exercised only against local fakes.
- **Anthropic adapter**: exercised through the real SDK against a local fake only, never against the real Anthropic API.
- **Public HTTPS URL on mobile data**: nothing is hosted, and no phone on mobile data has joined.
- **Real phones and a real classroom**: phones were emulated in Chromium only (360×740 touch). Projector sizes 1366×768 and 1920×1080 were tested in Chromium, not on a physical projector.
- **Load on a small cloud instance**: measured on a workstation only.

## Remaining integration steps (in order)

1. Choose a host, deploy with PostgreSQL (docs/DEPLOYMENT.md), and set `PUBLIC_BASE_URL` to the HTTPS domain.
2. `make host-password`; put the secrets in the host's secret store.
3. Configure the two provider endpoints. Run `make check` (no spend).
4. Optional, billable: `make record-replay` to freeze genuine answers for the rehearsal pack (for `AI_MODE=replay`).
5. Test from a real phone on mobile data; run `make load` on the target instance size.
6. Optional, billable: `make benchmark-plan SEED=42 COUNT=100`, then `make benchmark-live RUN_ID=…` with a request or cost ceiling, then `make export RUN_ID=…`.
7. Rehearse with DEMO.md and copy the offline file to the presenter laptop.

## Known limitations

- Single process by design (`WEB_CONCURRENCY=1`), and one live game per server.
- Class results (multiple choice, small N, social effects) and benchmark results (full grids) answer different questions and are never pooled (PROTOCOL.md §6).
- Self-correction is reported as N/A (not observable).
- Cost is shown only when a dated price table is supplied.
