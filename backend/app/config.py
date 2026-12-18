"""Runtime configuration (environment variables; see .env.example).

Credentials live only here, on the server. Nothing in this module is ever sent
to a browser.
"""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parent

AI_MODES = ("live", "replay", "simulation", "human_only")
PROVIDERS = ("openai_compat", "anthropic")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(REPO_DIR / ".env"), ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    app_env: str = Field("development", description="development | production | test")
    public_base_url: str = "http://localhost:4200"
    database_url: str = f"sqlite+aiosqlite:///{(REPO_DIR / 'data' / 'showcase.db').as_posix()}"
    session_secret: str = ""
    host_password_hash: str = ""
    dev_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    trust_proxy_headers: bool = False

    ai_mode: str = "simulation"
    standard_provider: str = "openai_compat"
    standard_base_url: str = ""
    standard_api_key: str = ""
    standard_model: str = ""
    standard_temperature: float | None = 0.0
    standard_reasoning_effort: str = ""  # e.g. "none" to switch thinking off where the provider allows it
    reasoning_provider: str = "openai_compat"
    reasoning_base_url: str = ""
    reasoning_api_key: str = ""
    reasoning_model: str = ""
    reasoning_effort: str = (
        ""  # provider-specific: e.g. "medium" (OpenAI-style) or a thinking budget for Anthropic
    )
    reasoning_max_output_tokens: int = 4096
    standard_max_output_tokens: int = 1024

    max_tool_calls: int = 4
    max_provider_requests: int = 200
    max_run_cost: float | None = None
    price_table_path: str = ""  # optional dated JSON rate table; unknown cost is reported as N/A
    model_timeout_seconds: float = 25.0
    agent_time_limit_seconds: float = 28.0
    data_retention_hours: int = 72

    data_dir: str = str(REPO_DIR / "data")
    static_dir: str = str(REPO_DIR / "frontend" / "dist")
    replay_dir: str = str(REPO_DIR / "data" / "replays")
    simulation_speed: float = 1.0  # test hook: scales simulated latencies
    answer_grace_ms: int = 250
    results_delay_seconds: float = 2.0
    countdown_seconds: float = 3.0

    @field_validator("ai_mode")
    @classmethod
    def _mode(cls, v: str) -> str:
        if v not in AI_MODES:
            raise ValueError(f"AI_MODE must be one of {AI_MODES}")
        return v

    @field_validator("standard_provider", "reasoning_provider")
    @classmethod
    def _prov(cls, v: str) -> str:
        if v not in PROVIDERS:
            raise ValueError(f"provider must be one of {PROVIDERS}")
        return v

    @field_validator("max_run_cost", "standard_temperature", mode="before")
    @classmethod
    def _empty_none(cls, v: object) -> object:
        return None if v == "" else v

    @field_validator("data_dir", "static_dir", "replay_dir", "price_table_path")
    @classmethod
    def _repo_relative(cls, v: str) -> str:
        """Relative paths in .env are relative to the repository root, whatever the working directory."""
        if v and not Path(v).is_absolute():
            return str((REPO_DIR / v).resolve())
        return v

    @field_validator("database_url")
    @classmethod
    def _sqlite_relative(cls, v: str) -> str:
        prefix = "sqlite+aiosqlite:///"
        if v.startswith(prefix) and not v[len(prefix) :].startswith("/") and not v.endswith(":memory:"):
            path = (REPO_DIR / v[len(prefix) :]).resolve()
            path.parent.mkdir(parents=True, exist_ok=True)
            return prefix + path.as_posix()
        return v

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def public_origin(self) -> str:
        u = urlparse(self.public_base_url)
        return f"{u.scheme}://{u.netloc}"

    def allowed_origins(self) -> list[str]:
        out = [self.public_origin]
        if not self.is_production:
            out += [o.strip() for o in self.dev_origins.split(",") if o.strip()]
            out += ["http://localhost:4200", "http://127.0.0.1:4200"]
        return list(dict.fromkeys(out))

    def secret(self) -> str:
        return self.session_secret or _ephemeral_secret()

    def public_url_problem(self) -> str | None:
        """Why the configured public URL is not safe for a QR code, or None."""
        u = urlparse(self.public_base_url)
        host = (u.hostname or "").lower()
        if u.scheme not in ("http", "https") or not host:
            return "PUBLIC_BASE_URL n'est pas une URL valide."
        private = (
            host in ("localhost", "0.0.0.0")  # noqa: S104
            or host.endswith(".local")
            or host.endswith(".internal")
            or host.startswith("127.")
            or host.startswith("10.")
            or host.startswith("192.168.")
            or any(host.startswith(f"172.{i}.") for i in range(16, 32))
            or "." not in host
        )
        if private:
            return "PUBLIC_BASE_URL pointe vers une adresse locale ou privée : un téléphone en données mobiles ne pourra pas rejoindre."
        if u.scheme != "https":
            return "PUBLIC_BASE_URL n'utilise pas HTTPS."
        return None


@lru_cache(maxsize=1)
def _ephemeral_secret() -> str:
    return secrets.token_urlsafe(32)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    s = Settings()  # type: ignore[call-arg]  # values come from the environment
    if s.is_production:
        missing = [k for k in ("session_secret", "host_password_hash") if not getattr(s, k)]
        if missing:
            raise RuntimeError(
                f"Missing required production settings: {', '.join(m.upper() for m in missing)}"
            )
    return s
