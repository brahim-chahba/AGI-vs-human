"""Anthropic Messages API adapter (official `anthropic` SDK).

- No SDK retries (max_retries=0): every request is counted and recorded by the caller.
- No server-side model fallbacks: the brief forbids silently substituting a different model,
  so a refusal is recorded as a provider error instead.
- Reasoning settings (adaptive thinking + effort) are recorded with every call.
- Thinking blocks are kept unchanged in the native history between tool calls; their
  text is never stored as an answer and never displayed (no private chain of thought).
"""

from __future__ import annotations

import time
from typing import Any

from ..base import ChatResult, Conversation, ProviderError, ToolCall, ToolSpec


class AnthropicProvider:
    provider_name = "anthropic"
    source_mode = "live"

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        base_url: str = "",
        thinking: bool = False,
        effort: str = "",
        max_output_tokens: int = 2048,
        client: Any = None,
    ):
        if not model:
            raise ProviderError("config", "model is required")
        if not api_key and client is None:
            raise ProviderError("config", "API key is required")
        self.api_key = api_key
        self.model = model
        self.base_url = base_url
        self.thinking = thinking
        self.effort = effort
        self.max_output_tokens = max_output_tokens
        self._client = client
        # Import the SDK now, not inside send(): the import is heavy and must never eat into a
        # question's answer window (it is preloaded at server startup when this provider is configured).
        import anthropic  # noqa: F401

    def settings(self) -> dict[str, Any]:
        s: dict[str, Any] = {"max_output_tokens": self.max_output_tokens}
        if self.thinking:
            s["thinking"] = "adaptive"
        if self.effort:
            s["effort"] = self.effort
        return s

    def _sdk(self, timeout: float) -> Any:
        if self._client is not None:
            return self._client
        import anthropic

        kwargs: dict[str, Any] = {"api_key": self.api_key, "max_retries": 0, "timeout": timeout}
        if self.base_url:
            kwargs["base_url"] = self.base_url
        return anthropic.AsyncAnthropic(**kwargs)

    def start(self, system: str, user_text: str) -> Conversation:
        conv = Conversation(system=system)
        conv.native = [{"role": "user", "content": user_text}]
        conv.transcript.append({"role": "system", "text": system})
        conv.add_user(user_text)
        return conv

    def add_user(self, conv: Conversation, text: str) -> None:
        conv.native.append({"role": "user", "content": text})
        conv.add_user(text)

    def add_tool_results(self, conv: Conversation, results: list[tuple[ToolCall, str, bool]]) -> None:
        # All tool results of one assistant turn go back in a single user message.
        conv.native.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": c.id,
                        "content": content,
                        **({"is_error": True} if err else {}),
                    }
                    for c, content, err in results
                ],
            }
        )
        conv.add_tool_results(results)

    def request_kwargs(self, conv: Conversation, tools: list[ToolSpec] | None) -> dict[str, Any]:
        kw: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_output_tokens,
            "system": conv.system,
            "messages": conv.native,
        }
        if self.thinking:
            kw["thinking"] = {"type": "adaptive"}
        if self.effort:
            kw["output_config"] = {"effort": self.effort}
        if tools:
            kw["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters} for t in tools
            ]
        return kw

    async def send(self, conv: Conversation, tools: list[ToolSpec] | None, timeout: float) -> ChatResult:
        import anthropic

        client = self._sdk(timeout)
        kw = self.request_kwargs(conv, tools)
        t0 = time.monotonic()
        try:
            msg = await client.with_options(timeout=timeout).messages.create(**kw)
        except anthropic.RateLimitError as e:
            raise ProviderError("rate_limit", "provider rate limit (429)", 429) from e
        except anthropic.APITimeoutError as e:
            raise ProviderError("timeout", "provider request timed out") from e
        except anthropic.APIConnectionError as e:
            raise ProviderError("connection", "connection error") from e
        except anthropic.APIStatusError as e:
            raise ProviderError("http", f"provider HTTP {e.status_code}", e.status_code) from e
        latency = int((time.monotonic() - t0) * 1000)
        if msg.stop_reason == "refusal":
            raise ProviderError("refusal", "the model declined the request (stop_reason=refusal)")
        texts: list[str] = []
        calls: list[ToolCall] = []
        for block in msg.content:
            if block.type == "text":
                texts.append(block.text)
            elif block.type == "tool_use":
                calls.append(ToolCall(id=block.id, name=block.name, arguments=block.input))
        usage = {
            "input_tokens": int(msg.usage.input_tokens or 0),
            "output_tokens": int(msg.usage.output_tokens or 0),
        }
        raw = msg.to_dict()
        # Never persist thinking text (private reasoning); keep only that a block existed.
        raw_content = []
        for b in raw.get("content", []):
            if b.get("type") in ("thinking", "redacted_thinking"):
                raw_content.append({"type": b.get("type"), "omitted": True})
            else:
                raw_content.append(b)
        raw["content"] = raw_content
        res = ChatResult(
            text="".join(texts),
            tool_calls=calls,
            usage=usage,
            finish_reason=str(msg.stop_reason or ""),
            latency_ms=latency,
            raw=raw,
        )
        # Pass the full content (thinking blocks included, unchanged) back on the next turn.
        conv.native.append({"role": "assistant", "content": msg.content})
        conv.add_assistant(res)
        return res

    async def readiness(self) -> dict[str, Any]:
        """Free check: retrieve the configured model. No message is created."""
        import anthropic

        try:
            client = self._sdk(8.0)
            m = await client.models.retrieve(self.model)
        except anthropic.AuthenticationError:
            return {"ok": False, "detail": "clé refusée par le fournisseur"}
        except anthropic.NotFoundError:
            return {"ok": False, "detail": f"modèle {self.model} introuvable"}
        except anthropic.APIConnectionError:
            return {"ok": False, "detail": "connexion impossible"}
        except anthropic.APIStatusError as e:
            return {"ok": None, "detail": f"vérification impossible (HTTP {e.status_code})"}
        return {"ok": True, "detail": f"modèle {getattr(m, 'id', self.model)} disponible"}
