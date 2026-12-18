"""Build the provider for a system and an operating mode from server-side settings."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from ..config import Settings
from .base import Provider, ProviderError
from .providers.openai_compat import OpenAICompatProvider
from .providers.simulation import SimulatedProvider
from .replay import RecordingProvider, ReplayProvider, ReplayStore


def _base(system: str) -> str:
    # The agent inherits the reasoning model and its settings.
    return "standard" if system == "standard" else "reasoning"


def provider_config(s: Settings, system: str) -> dict[str, Any]:
    b = _base(system)
    return {
        "provider": getattr(s, f"{b}_provider"),
        "base_url": getattr(s, f"{b}_base_url"),
        "api_key": getattr(s, f"{b}_api_key"),
        "model": getattr(s, f"{b}_model"),
        "effort": s.reasoning_effort if b == "reasoning" else s.standard_reasoning_effort,
        "thinking": b == "reasoning",
        "temperature": s.standard_temperature if b == "standard" else None,
        "max_output_tokens": s.reasoning_max_output_tokens
        if b == "reasoning"
        else s.standard_max_output_tokens,
    }


def _is_local(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".internal")


def config_problem(s: Settings, system: str) -> str | None:
    c = provider_config(s, system)
    if not c["model"]:
        return f"{_base(system).upper()}_MODEL n'est pas configuré"
    if c["provider"] == "openai_compat":
        if not c["base_url"]:
            return f"{_base(system).upper()}_BASE_URL n'est pas configuré"
        if not c["api_key"] and not _is_local(c["base_url"]):
            return f"{_base(system).upper()}_API_KEY est vide"
    elif not c["api_key"]:
        return f"{_base(system).upper()}_API_KEY est vide"
    return None


def _live(
    s: Settings, system: str, *, api_key_override: str | None = None, transport: Any = None
) -> Provider:
    c = provider_config(s, system)
    key = c["api_key"] if api_key_override is None else api_key_override
    if c["provider"] == "anthropic":
        from .providers.anthropic_provider import AnthropicProvider

        return AnthropicProvider(
            key,
            c["model"],
            base_url=c["base_url"],
            thinking=c["thinking"],
            effort=c["effort"],
            max_output_tokens=c["max_output_tokens"],
        )
    return OpenAICompatProvider(
        c["base_url"],
        key,
        c["model"],
        temperature=c["temperature"],
        reasoning_effort=c["effort"],
        max_output_tokens=c["max_output_tokens"],
        transport=transport,
    )


def make_provider(
    s: Settings,
    system: str,
    mode: str,
    *,
    replay_store: ReplayStore | None = None,
    record_file: str | None = None,
    sim_speed: float | None = None,
    transport: Any = None,
) -> Provider:
    if mode == "simulation":
        return SimulatedProvider(system, s.simulation_speed if sim_speed is None else sim_speed)
    if mode == "human_only":
        raise ProviderError("config", "mode humains seulement")
    if mode == "replay":
        c = provider_config(s, system)
        if not c["model"]:
            raise ProviderError("config", "modèle non configuré : impossible d'identifier l'enregistrement")
        spec = (
            _live(s, system, api_key_override="replay-only", transport=transport)
            if c["base_url"] or c["provider"] == "anthropic"
            else None
        )
        settings = spec.settings() if spec else {}
        return ReplayProvider(
            replay_store or ReplayStore(s.replay_dir),
            c["provider"],
            c["model"],
            settings,
            speed=s.simulation_speed if sim_speed is None else sim_speed,
        )
    problem = config_problem(s, system)
    if problem:
        raise ProviderError("config", problem)
    p = _live(s, system, transport=transport)
    if record_file:
        return RecordingProvider(p, replay_store or ReplayStore(s.replay_dir), record_file)  # type: ignore[return-value]
    return p
