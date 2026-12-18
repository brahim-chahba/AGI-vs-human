# Beyond Training — Humains vs IA

A live classroom quiz show in which students answer ARC-style grid puzzles on their phones, competing against three AI contestants (Standard LLM, Reasoning LLM, and the same reasoning model given a verifier tool). Alongside it is an automated 100-task benchmark with matched comparisons.

- **Phones** (`/`): scan the QR code, type a pseudonym (no account, no e-mail), tap A/B/C/D.
- **Presenter / projector** (`/host` → `/host/<id>`): the projected game screen with keyboard controls.
- **Read-only projector** (`/show/<CODE>`): an optional second screen.
- **Results** (`/results`, public aggregates) and **review** (`/host/review/<id>`, presenter only), with two separate tabs: « Classe en direct » and « Benchmark automatisé ».

French presenter run sheet: [DEMO.md](DEMO.md) · Scientific protocol: [PROTOCOL.md](PROTOCOL.md) · Hosting: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) · Troubleshooting: [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)

## Shortest local start (no key, no paid call)

Requirements: Python 3.11+, [uv](https://docs.astral.sh/uv/), Node 22, make.

```bash
make setup          # deps, .env with a random SESSION_SECRET, AI_MODE=simulation, DB migrated
make host-password  # optional: stable presenter password (otherwise a one-time one is printed at startup)
make start          # builds the frontend and serves everything at http://127.0.0.1:4200
```

Open `http://127.0.0.1:4200/host`, log in, then click **Créer la partie**. Project that window and press `F` for full screen. For phones on the classroom Wi-Fi, run `make start HOST=0.0.0.0` and set `PUBLIC_BASE_URL=http://<PC-IP>:4200` in `.env`. Phones on mobile data need a public HTTPS deployment (see below).

Development with hot reload: `make dev` (API on :4200, Vite on :5173 with a proxy).

Offline presenter fallback (total network failure): `make rehearsal` writes `build/rehearsal/rehearsal-*.html`. It is a single self-contained file containing the four puzzles, a timer, and manual show-of-hands counts. Answers are hidden until you press « Révéler ». It is presenter-only and is never part of the public bundle.

## Tests

| Command | What it runs | Paid calls |
|---|---|---|
| `make test` | ruff + mypy, pytest (engine, API, security/leaks, realtime, AI adapters against a local fake OpenAI-compatible server, benchmark scoring against hand-calculated fixtures, 50-participant load test), tsc, vitest, production build | none |
| `make e2e` | Playwright: a full class (projector + 3 phones in separate browser contexts) and a phone refresh, against a throwaway server in simulation mode. Set `CHROMIUM_PATH=/usr/bin/chromium` to use a system browser, or run `npx playwright install chromium` first | none |
| `make load` | the 50-participant load test alone (latency, receipts, constant AI job count) | none |
| `TEST_DATABASE_URL=postgresql+asyncpg://… uv run pytest tests/test_postgres.py` (in `backend/`) | Alembic migrations, a full game, and uniqueness on PostgreSQL (the database is wiped) | none |

## AI modes and providers

All provider calls happen on the server. Keys live only in `.env` or the host's secret store and never reach a browser or the frontend build. Every AI answer carries its source label in storage, the UI and exports:

| `AI_MODE` | Behaviour | Label |
|---|---|---|
| `simulation` (default) | Simulated answers for rehearsal. Excluded from all research results | « Simulation » |
| `replay` | Genuine responses recorded earlier for this **exact** pack (hash-checked). A different puzzle never reuses a recording; if no recording exists, the AI is shown as unavailable | « Exécution enregistrée » |
| `live` | Real calls, capped by `MAX_PROVIDER_REQUESTS` / `MAX_RUN_COST` and `MODEL_TIMEOUT_SECONDS` | « IA en direct » |
| `human_only` | AIs do not play | — |

Configure two endpoints in `.env`. The agent inherits the reasoning settings.

```ini
AI_MODE=live
STANDARD_PROVIDER=openai_compat          # or anthropic
STANDARD_BASE_URL=https://…/v1           # any OpenAI-compatible /chat/completions endpoint
STANDARD_API_KEY=…
STANDARD_MODEL=…
REASONING_PROVIDER=openai_compat
REASONING_BASE_URL=https://…/v1
REASONING_API_KEY=…
REASONING_MODEL=…
REASONING_EFFORT=medium                  # passed through as-is; empty = provider default
MAX_PROVIDER_REQUESTS=200
MAX_RUN_COST=                            # needs PRICE_TABLE_PATH (dated rates), otherwise calls are refused
```

There is no silent fallback. If a model fails, times out, refuses, or the budget is exhausted, that system shows « Indisponible », « Délai dépassé » or « Erreur du fournisseur » and the class continues. A different model is never substituted. Check readiness without spending anything: `make check`, or the presenter home page.

To record a genuine replay of the rehearsal pack before class (billable, at most 18 answers): `make record-replay` with `AI_MODE=live` and keys configured. Then set `AI_MODE=replay`.

## Benchmark

```bash
make benchmark-plan SEED=42 COUNT=100      # freeze the manifest (hash-checked), cost estimate, no call
make benchmark-dry-run                     # 480 simulated predictions, labelled, excluded from results
make benchmark-live RUN_ID=ensah-01        # billable: AI_MODE=live + keys + ceiling + typed confirmation
make benchmark-resume RUN_ID=ensah-01      # same frozen manifest, committed predictions skipped
make export RUN_ID=ensah-01                # build/exports: JSON, predictions CSV, summary CSV, manifest
```

The scored results appear in the review page under « Benchmark automatisé ». Before any live run, that tab states that no benchmark has been run.

## HTTPS deployment checklist (summary of docs/DEPLOYMENT.md)

- [ ] One container or process (`WEB_CONCURRENCY=1`). The app refuses to start with more, because game timers live in-process.
- [ ] PostgreSQL (`DATABASE_URL=postgresql+asyncpg://…`) on persistent storage; migrations run at startup.
- [ ] `APP_ENV=production`, `SESSION_SECRET` (≥ 32 random chars) and `HOST_PASSWORD_HASH` set; the app refuses to start without them.
- [ ] `PUBLIC_BASE_URL=https://your-domain`. Cookies become `Secure`, and origin checks use this exact origin.
- [ ] A reverse proxy terminates TLS, forwards WebSocket upgrades on `/ws/`, and allows long-lived connections (read timeout ≥ 60 s). Set `TRUST_PROXY_HEADERS=true` only behind it.
- [ ] Health check on `/api/health`; readiness on `/api/ready`.
- [ ] Persistent volume for `DATA_DIR` (replays, manifests, exports), plus database backups.
- [ ] Test from a phone **on mobile data** (Wi-Fi off) before class.

`docker compose up --build` runs the app with PostgreSQL (see `docker-compose.yml`).

## Limitations

- Single process by design: no horizontal scaling. One live game at a time per server.
- Multiple-choice options in class versus full-grid answers in the benchmark: class results and benchmark results are reported separately and never pooled (see PROTOCOL.md).
- Simulation and replay are for rehearsal and resilience. Simulations never enter measured results, and a replay is not an additional independent observation.
- Not verified in this repository's build environment: building and running the Docker image (its steps are replayed without Docker by `make image-smoke`), real provider keys, a public HTTPS URL on mobile data, and a real classroom. See the handoff report.
