"""Operator commands.

python -m app.cli hash-password            (reads the password from stdin, prints an argon2 hash)
python -m app.cli init-env                 (creates ../.env from .env.example with a random SESSION_SECRET)
python -m app.cli set-host-password        (asks twice, writes HOST_PASSWORD_HASH into ../.env)
python -m app.cli record-replay --pack rehearsal-v1 --confirm-spend
python -m app.cli cleanup                  (delete sessions past DATA_RETENTION_HOURS)
python -m app.cli migrate
python -m app.cli check                    (configuration and readiness, no paid calls)
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import secrets
import sys
from pathlib import Path

from .api.security import hash_password
from .config import REPO_DIR, get_settings
from .storage.db import Database

ENV_FILE = REPO_DIR / ".env"


def set_env_value(path: Path, key: str, value: str) -> None:
    """Replace or append KEY='value' (single quotes: no $-interpolation by dotenv or Compose)."""
    line = f"{key}='{value}'"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    for i, ln in enumerate(lines):
        if ln.split("=", 1)[0].strip() == key:
            lines[i] = line
            break
    else:
        lines.append(line)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o600)


def init_env() -> int:
    if ENV_FILE.exists():
        print(f"{ENV_FILE} existe déjà : inchangé.")
        return 0
    ENV_FILE.write_text((REPO_DIR / ".env.example").read_text(encoding="utf-8"), encoding="utf-8")
    set_env_value(ENV_FILE, "SESSION_SECRET", secrets.token_urlsafe(48))
    print(f"{ENV_FILE} créé (SESSION_SECRET aléatoire, AI_MODE=simulation, aucune clé).")
    return 0


GROQ = "https://api.groq.com/openai/v1"
SUBQ = "https://api.subq.ai/v1"
_STANDARD = {
    "groq": {
        "STANDARD_BASE_URL": GROQ,
        "STANDARD_MODEL": "qwen/qwen3.8-27b",
        "STANDARD_TEMPERATURE": "0",
        "STANDARD_REASONING_EFFORT": "none",
        "STANDARD_MAX_OUTPUT_TOKENS": "1024",
    },
    "subq": {
        "STANDARD_BASE_URL": SUBQ,
        "STANDARD_MODEL": "subq-savant-1.4",
        "STANDARD_TEMPERATURE": "",
        "STANDARD_REASONING_EFFORT": "",
        "STANDARD_MAX_OUTPUT_TOKENS": "4096",
    },
}
_REASONING = {
    "groq": {
        "REASONING_BASE_URL": GROQ,
        "REASONING_MODEL": "openai/gpt-oss-120b",
        "REASONING_EFFORT": "medium",
        "REASONING_MAX_OUTPUT_TOKENS": "8000",
    },
    "subq": {
        "REASONING_BASE_URL": SUBQ,
        "REASONING_MODEL": "subq-savant-1.4",
        "REASONING_EFFORT": "",
        "REASONING_MAX_OUTPUT_TOKENS": "16000",
    },
}
# The presenter switches presets explicitly before class; nothing switches models during a game.
AI_PRESETS = {"main": ("groq", "subq"), "groq": ("groq", "groq"), "subq": ("subq", "subq")}


def apply_ai_preset(name: str, env: Path = ENV_FILE) -> int:
    """Point the two provider blocks at Groq and/or SubQ, using GROQ_API_KEY / SUBQ_API_KEY from .env."""
    if name not in AI_PRESETS:
        print(f"Préréglage inconnu : {name} (choix : {', '.join(AI_PRESETS)})", file=sys.stderr)
        return 2
    values = {}
    for line in env.read_text(encoding="utf-8").splitlines() if env.exists() else []:
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip().strip("'\"")
    std, rsn = AI_PRESETS[name]
    keys = {"groq": values.get("GROQ_API_KEY", ""), "subq": values.get("SUBQ_API_KEY", "")}
    missing = sorted({p.upper() + "_API_KEY" for p in (std, rsn) if not keys[p]})
    if missing:
        print(f"Clé manquante dans {env} : {', '.join(missing)}", file=sys.stderr)
        return 2
    updates = {
        "STANDARD_PROVIDER": "openai_compat",
        "STANDARD_API_KEY": keys[std],
        **_STANDARD[std],
        "REASONING_PROVIDER": "openai_compat",
        "REASONING_API_KEY": keys[rsn],
        **_REASONING[rsn],
    }
    for k, v in updates.items():
        set_env_value(env, k, v)
    print(
        f"Préréglage IA « {name} » : Standard = {_STANDARD[std]['STANDARD_MODEL']}, "
        f"Reasoning/Agent = {_REASONING[rsn]['REASONING_MODEL']}. Redémarrez le serveur, puis « Revérifier »."
    )
    return 0


async def amain(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hash-password")
    sub.add_parser("init-env")
    sub.add_parser("set-host-password")
    rr = sub.add_parser("record-replay")
    rr.add_argument("--pack", default="rehearsal-v1")
    rr.add_argument("--confirm-spend", action="store_true")
    sub.add_parser("cleanup")
    sub.add_parser("migrate")
    sub.add_parser("check")
    pr = sub.add_parser("ai-preset")
    pr.add_argument("name", choices=sorted(AI_PRESETS))
    a = ap.parse_args(argv)

    if a.cmd == "hash-password":
        pw = (
            getpass.getpass("Mot de passe présentateur : ")
            if sys.stdin.isatty()
            else sys.stdin.readline().rstrip("\n")
        )
        if len(pw) < 10:
            print("Mot de passe trop court (10 caractères minimum).", file=sys.stderr)
            return 2
        print(hash_password(pw))
        return 0
    if a.cmd == "init-env":
        return init_env()
    if a.cmd == "ai-preset":
        return apply_ai_preset(a.name)
    if a.cmd == "set-host-password":
        pw = getpass.getpass("Nouveau mot de passe présentateur (10 caractères min.) : ")
        if len(pw) < 10 or pw != getpass.getpass("Confirmez : "):
            print("Mot de passe trop court ou différent.", file=sys.stderr)
            return 2
        init_env()
        set_env_value(ENV_FILE, "HOST_PASSWORD_HASH", hash_password(pw))
        print(f"HOST_PASSWORD_HASH écrit dans {ENV_FILE}. Redémarrez le serveur.")
        return 0
    s = get_settings()
    if a.cmd == "record-replay":
        if not a.confirm_spend:
            print("Enregistrement = appels facturables. Relancez avec --confirm-spend.", file=sys.stderr)
            return 2
        from .ai.record import record_pack

        print(json.dumps(await record_pack(s, a.pack), indent=1, ensure_ascii=False))
        return 0
    db = Database(s.database_url)
    try:
        await db.migrate()
        if a.cmd == "migrate":
            print("database at head")
        elif a.cmd in ("cleanup", "check"):
            from .sessions.service import GameService

            class _Null:
                async def emit(self, *args: object, **kw: object) -> None:
                    return None

            svc = GameService(db, s, _Null())
            if a.cmd == "cleanup":
                print(f"deleted {await svc.cleanup_expired()} expired session(s)")
            else:
                print(json.dumps(await svc.readiness(), indent=1, ensure_ascii=False))
    finally:
        await db.dispose()
    return 0


def main() -> None:
    sys.exit(asyncio.run(amain(sys.argv[1:])))


if __name__ == "__main__":
    main()
