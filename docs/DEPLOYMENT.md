# Deployment (any host)

No hosting vendor is assumed. The app is **one container** (frontend + API + WebSocket) plus **PostgreSQL**. A static frontend alone does not work: the game state, timers and AI calls live on the server.

## 1. Build and run

```bash
docker build -t beyond-training .
docker run -d --name bt -p 127.0.0.1:4200:4200 --env-file .env \
  -e DATABASE_URL=postgresql+asyncpg://USER:PASS@DBHOST:5432/beyond_training \
  -v bt-data:/app/data beyond-training
```

Or use `docker compose up --build -d`, which bundles PostgreSQL 16 with a persistent volume. Without Docker: `make setup && make build`, then `cd backend && uv run uvicorn app.main:app --host 127.0.0.1 --port 4200 --workers 1 --proxy-headers`, under systemd or a similar supervisor.

## 2. Required environment (production)

| Variable | Value |
|---|---|
| `APP_ENV` | `production` (the app refuses to start without the two secrets below) |
| `PUBLIC_BASE_URL` | `https://your-domain`: the exact origin phones will open; used for the QR code, CSRF and WebSocket origin checks |
| `SESSION_SECRET` | ≥ 32 random characters (`python -c "import secrets;print(secrets.token_urlsafe(48))"`) |
| `HOST_PASSWORD_HASH` | output of `make host-password` (argon2). Store it single-quoted in `.env`, because it contains `$` |
| `DATABASE_URL` | `postgresql+asyncpg://…` |
| `TRUST_PROXY_HEADERS` | `true` only behind your TLS proxy (client IPs for rate limiting) |
| `AI_MODE` + provider variables | see `.env.example`. Keys belong in the host's secret store, never in the image or the frontend |
| `DATA_RETENTION_HOURS` | classroom data lifetime (default 72) |

## 3. Single process (persistent worker)

Run **exactly one** app process (`WEB_CONCURRENCY=1`; the app refuses any other value). Game timers, the AI job queue and WebSocket rooms live in that process. AI jobs are also persisted with a uniqueness constraint per question, system and attempt, so a restart resumes the game from the database without duplicating billable calls. Do not autoscale horizontally. The 50-participant load test passed on a development workstation; it has not been measured on a small cloud instance, so run `make load` on your target size before class.

## 4. HTTPS, WebSockets and proxy timeouts

Terminate TLS at a reverse proxy, then forward to `127.0.0.1:4200`.
- Forward WebSocket upgrades on **`/ws/`** (Socket.IO path `/ws/socket.io`).
- Set a read and idle timeout of **≥ 60 s** for `/ws/`, and disable response buffering there.
- Pass `Host`, `X-Forwarded-For` and `X-Forwarded-Proto`.
- Keep the request-body limit small; the app caps bodies at 16 KB.

Example (nginx):

```nginx
location /ws/ {
    proxy_pass http://127.0.0.1:4200;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 120s;
    proxy_buffering off;
}
location / {
    proxy_pass http://127.0.0.1:4200;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

Caddy: `your-domain { reverse_proxy 127.0.0.1:4200 }` (WebSockets work by default).

If Socket.IO cannot connect, phones fall back to HTTP long-polling and keep working, with slightly higher latency.

## 5. Database migrations

Alembic migrations run automatically at startup and are idempotent. To run them separately: `make migrate`, or `docker exec bt python -m app.cli migrate`. Check the revision with `select version_num from alembic_version;`.

## 6. Health checks

- `GET /api/health`: liveness (the process answers). Used by the Docker `HEALTHCHECK`.
- `GET /api/ready`: database, migrations, public URL suitability and AI mode readiness. It makes no paid calls.
- `make check` prints the same readiness report from the command line.

## 7. Backup, retention and rollback

- **Backup**: `pg_dump -Fc beyond_training > bt-$(date +%F).dump`, plus the `/app/data` volume (replays, manifests, exports). Back up before every upgrade.
- **Retention**: expired sessions are deleted every 10 minutes (`DATA_RETENTION_HOURS`). The presenter can delete a session immediately. `make cleanup` does the same on demand.
- **Rollback**: redeploy the previous image tag. If the newer version added migrations, restore the pre-upgrade dump, or run `alembic downgrade <rev>` from `backend/` with `DATABASE_URL` set, before starting the old image.

## 8. Before class: on-site checks

1. Open `https://your-domain/host` and confirm the readiness panel is all green.
2. **On a phone using mobile data (Wi-Fi off)**: scan the QR code, join, answer, and check the projector updates within about a second.
3. Delete the test session from its review page.
4. Copy the offline rehearsal file (`make rehearsal`) to the presenter laptop.
