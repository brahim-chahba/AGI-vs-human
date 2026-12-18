#!/usr/bin/env bash
# Replays the Dockerfile's steps WITHOUT a container runtime, for machines with no Docker.
# It is not a substitute for `docker build`: base images, apt layers and uv 0.8 are not used.
# What it does check: the build context as filtered by .dockerignore contains everything the
# build needs; `npm ci` + build and `uv sync --frozen --no-dev --no-install-project` succeed on
# that context; the app starts with the image's env, layout and CMD while the code directories
# are read-only (only /app/data writable, as for the non-root user), and the HEALTHCHECK passes.
#
#   scripts/image-smoke.sh                 # SQLite in the data volume
#   SMOKE_DATABASE_URL=postgresql+asyncpg://... scripts/image-smoke.sh   # as docker-compose
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${SMOKE_DIR:-$(mktemp -d -t image-smoke.XXXXXX)}"
PORT="${SMOKE_PORT:-8124}"
CTX="$WORK/context" ROOT="$WORK/app"
echo "== work dir: $WORK"
rm -rf "$CTX" "$ROOT" && mkdir -p "$CTX" "$ROOT"

echo "== 1. build context filtered by .dockerignore"
python3 - "$HERE" "$CTX" <<'PY'
import os, re, shutil, sys
src, dst = sys.argv[1:]
rules = []
for line in open(os.path.join(src, ".dockerignore")):
    line = line.strip()
    if not line or line.startswith("#"):
        continue
    neg = line.startswith("!")
    pat = line[1:] if neg else line
    rx = re.escape(pat.strip("/")).replace(r"\*\*/", "(.*/)?").replace(r"\*\*", ".*")
    rx = rx.replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
    rules.append((re.compile(rx + "$"), neg))
def excluded(rel):
    parts = rel.split("/")
    for i in range(1, len(parts) + 1):  # a matching parent directory excludes its contents
        out = None
        for rx, neg in rules:
            if rx.match("/".join(parts[:i])):
                out = not neg
        if out:
            return True
    return False
n = 0
for d, dirs, files in os.walk(src):
    reld = os.path.relpath(d, src)
    reld = "" if reld == "." else reld + "/"
    dirs[:] = [x for x in dirs if not excluded(reld + x)]
    for f in files:
        rel = reld + f
        if excluded(rel):
            continue
        os.makedirs(os.path.join(dst, reld), exist_ok=True)
        shutil.copy2(os.path.join(src, rel), os.path.join(dst, rel), follow_symlinks=False)
        n += 1
print(f"   {n} files in context")
PY
for must_not in .env data build frontend/dist frontend/node_modules backend/.venv; do
  [ ! -e "$CTX/$must_not" ] || { echo "context leaks $must_not"; exit 1; }
done

echo "== 2. frontend stage: npm ci + build (context files only)"
mkdir -p "$WORK/fe" && cp "$CTX/frontend/package.json" "$CTX/frontend/package-lock.json" "$WORK/fe/"
(cd "$WORK/fe" && npm ci --no-audit --no-fund --loglevel=error >/dev/null)
cp -r "$CTX/frontend/." "$WORK/fe/"
(cd "$WORK/fe" && npm run build >/dev/null) && echo "   build ok"

echo "== 3. runtime stage: uv sync --frozen --no-dev --no-install-project"
mkdir -p "$ROOT/backend"
cp "$CTX/backend/pyproject.toml" "$CTX/backend/uv.lock" "$ROOT/backend/"
(cd "$ROOT/backend" && UV_PROJECT_ENVIRONMENT="$WORK/venv" UV_LINK_MODE=copy uv sync --frozen --no-dev --no-install-project -q)
cp -r "$CTX/backend/." "$ROOT/backend/"
cp "$CTX/.env.example" "$ROOT/.env.example"
mkdir -p "$ROOT/frontend" && cp -r "$WORK/fe/dist" "$ROOT/frontend/dist"
mkdir -p "$ROOT/data"
if "$WORK/venv/bin/python" -c "import pytest" 2>/dev/null; then echo "dev dependency in runtime env"; exit 1; fi
chmod -R a-w "$ROOT/backend" "$ROOT/frontend" "$WORK/venv"   # only the data volume stays writable

echo "== 4. start with the image's env and CMD"
SECRET="$("$WORK/venv/bin/python" -c 'import secrets;print(secrets.token_urlsafe(32))')"
HASH="$("$WORK/venv/bin/python" -c 'from argon2 import PasswordHasher;print(PasswordHasher().hash("smoke-password"))')"
cleanup() { [ -n "${PID:-}" ] && kill "$PID" 2>/dev/null || true; chmod -R u+w "$WORK" 2>/dev/null || true; }
trap cleanup EXIT
(
  cd "$ROOT/backend"
  env -i HOME="$WORK" PATH="$WORK/venv/bin:/usr/bin:/bin" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    APP_ENV=production STATIC_DIR="$ROOT/frontend/dist" DATA_DIR="$ROOT/data" REPLAY_DIR="$ROOT/data/replays" \
    WEB_CONCURRENCY=1 PORT="$PORT" SESSION_SECRET="$SECRET" HOST_PASSWORD_HASH="$HASH" \
    PUBLIC_BASE_URL="http://127.0.0.1:$PORT" ${SMOKE_DATABASE_URL:+DATABASE_URL="$SMOKE_DATABASE_URL"} \
    sh -c 'exec uvicorn app.main:app --host 127.0.0.1 --port ${PORT} --workers 1 --proxy-headers --forwarded-allow-ips=${FORWARDED_ALLOW_IPS:-127.0.0.1}'
) >"$WORK/server.log" 2>&1 &
PID=$!
for _ in $(seq 1 120); do
  "$WORK/venv/bin/python" -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:$PORT/api/health',timeout=2)" 2>/dev/null && break
  kill -0 "$PID" 2>/dev/null || { cat "$WORK/server.log"; echo "server exited"; exit 1; }
  sleep 1
done

echo "== 5. HEALTHCHECK command and smoke requests"
PORT="$PORT" "$WORK/venv/bin/python" -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"4200\")}/api/health',timeout=4)"
echo "   healthcheck ok"
PORT="$PORT" "$WORK/venv/bin/python" - <<'PY'
import http.cookiejar, json, os, urllib.request
base = f"http://127.0.0.1:{os.environ['PORT']}"
jar = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
html = op.open(base + "/").read().decode()
assert '<div id="root">' in html, "SPA index not served"
r = op.open(base + "/host/abc")
assert r.status == 200, "SPA deep link"
ready = json.load(op.open(base + "/api/ready"))
print("   ready:", {k: ready[k] for k in ready if k != "checks"})
req = urllib.request.Request(base + "/api/auth/login", data=json.dumps({"password": "smoke-password"}).encode(),
                             headers={"Content-Type": "application/json", "Origin": base})
assert op.open(req).status == 200, "host login"
print("   SPA, ready, host login ok")
PY
for w in "$ROOT/backend" "$ROOT/frontend"; do
  [ -z "$(find "$w" -newer "$WORK/server.log" -type f 2>/dev/null | head -1)" ] || { echo "wrote into $w"; exit 1; }
done
grep -iE "error|traceback" "$WORK/server.log" && { echo "errors in server log"; exit 1; } || true
echo "== image smoke OK ($( ls "$ROOT/data" | tr '\n' ' '))"
