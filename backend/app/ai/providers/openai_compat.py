"""OpenAI-compatible Chat Completions adapter (httpx).

Works with any endpoint implementing POST {base_url}/chat/completions with
optional function tools (OpenAI, OpenRouter, Groq, Together, vLLM, Ollama,
LM Studio, ...). Credentials come from server-side settings only. No automatic
retries: every request is counted and recorded by the caller.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from ..base import ChatResult, Conversation, ProviderError, ToolCall, ToolSpec


def _error_detail(resp: httpx.Response) -> str:
    """The provider's own error code and message, shortened (e.g. Groq's tool_use_failed), for the host log."""
    try:
        err = resp.json().get("error")
    except (ValueError, AttributeError):
        return ""
    if not isinstance(err, dict):
        return ""
    text = " ".join(str(x) for x in (err.get("code") or err.get("type"), err.get("message")) if x)
    return f" : {text[:160]}" if text else ""


class OpenAICompatProvider:
    provider_name = "openai_compat"
    source_mode = "live"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        temperature: float | None = None,
        reasoning_effort: str = "",
        max_output_tokens: int = 1024,
        token_param: str = "max_tokens",
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not base_url or not model:
            raise ProviderError("config", "base URL and model are required")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.reasoning_effort = reasoning_effort
        self.max_output_tokens = max_output_tokens
        self.token_param = token_param
        self._transport = transport

    def settings(self) -> dict[str, Any]:
        s: dict[str, Any] = {"max_output_tokens": self.max_output_tokens}
        if self.temperature is not None:
            s["temperature"] = self.temperature
        if self.reasoning_effort:
            s["reasoning_effort"] = self.reasoning_effort
        return s

    def _client(self, timeout: float) -> httpx.AsyncClient:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return httpx.AsyncClient(timeout=timeout, headers=headers, transport=self._transport)

    def start(self, system: str, user_text: str) -> Conversation:
        conv = Conversation(system=system)
        conv.native = [{"role": "system", "content": system}, {"role": "user", "content": user_text}]
        conv.transcript.append({"role": "system", "text": system})
        conv.add_user(user_text)
        return conv

    def add_user(self, conv: Conversation, text: str) -> None:
        conv.native.append({"role": "user", "content": text})
        conv.add_user(text)

    def add_tool_results(self, conv: Conversation, results: list[tuple[ToolCall, str, bool]]) -> None:
        for call, content, _err in results:
            conv.native.append({"role": "tool", "tool_call_id": call.id, "content": content})
        conv.add_tool_results(results)

    def request_body(self, conv: Conversation, tools: list[ToolSpec] | None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": conv.native,
            self.token_param: self.max_output_tokens,
        }
        if self.temperature is not None:
            body["temperature"] = self.temperature
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
                }
                for t in tools
            ]
            body["tool_choice"] = "auto"
        return body

    async def send(self, conv: Conversation, tools: list[ToolSpec] | None, timeout: float) -> ChatResult:
        body = self.request_body(conv, tools)
        t0 = time.monotonic()
        try:
            async with self._client(timeout) as client:
                resp = await client.post(f"{self.base_url}/chat/completions", json=body)
        except httpx.TimeoutException as e:
            raise ProviderError("timeout", "provider request timed out") from e
        except httpx.HTTPError as e:
            raise ProviderError("connection", f"connection error: {type(e).__name__}") from e
        latency = int((time.monotonic() - t0) * 1000)
        if resp.status_code == 429:
            raise ProviderError("rate_limit", "provider rate limit (429)", 429)
        if resp.status_code >= 400:
            raise ProviderError(
                "http", f"provider HTTP {resp.status_code}{_error_detail(resp)}", resp.status_code
            )
        try:
            data = resp.json()
            choice = data["choices"][0]
            msg = choice["message"]
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise ProviderError("invalid_response", "malformed provider response") from e
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            raw = fn.get("arguments", "")
            try:
                args = json.loads(raw) if isinstance(raw, str) else raw
                err = None
            except json.JSONDecodeError:
                args, err = None, "arguments are not valid JSON"
            calls.append(
                ToolCall(
                    id=str(tc.get("id", "")), name=str(fn.get("name", "")), arguments=args, parse_error=err
                )
            )
        usage_raw = data.get("usage") or {}
        usage = {
            "input_tokens": int(usage_raw.get("prompt_tokens") or 0),
            "output_tokens": int(usage_raw.get("completion_tokens") or 0),
        }
        details = usage_raw.get("completion_tokens_details") or {}
        if details.get("reasoning_tokens"):
            usage["reasoning_tokens"] = int(details["reasoning_tokens"])
        res = ChatResult(
            text=msg.get("content") or "",
            tool_calls=calls,
            usage=usage,
            finish_reason=str(choice.get("finish_reason") or ""),
            latency_ms=latency,
            raw=data,
        )
        # Keep the assistant message (with tool calls) in the native history.
        native_msg: dict[str, Any] = {"role": "assistant", "content": msg.get("content")}
        if msg.get("tool_calls"):
            native_msg["tool_calls"] = msg["tool_calls"]
        conv.native.append(native_msg)
        conv.add_assistant(res)
        return res

    async def readiness(self) -> dict[str, Any]:
        """Free check: list models and confirm the configured one is served. No completion is requested."""
        resp = None
        for attempt in range(2):  # one retry: a single slow /models response is not a configuration fault
            try:
                async with self._client(8.0) as client:
                    resp = await client.get(f"{self.base_url}/models")
                break
            except httpx.TimeoutException as e:
                if attempt == 1:
                    return {"ok": False, "detail": f"connexion impossible ({type(e).__name__}, 2 essais)"}
            except httpx.HTTPError as e:
                return {"ok": False, "detail": f"connexion impossible ({type(e).__name__})"}
        assert resp is not None
        if resp.status_code in (401, 403):
            return {"ok": False, "detail": "clé refusée par le fournisseur"}
        if resp.status_code >= 400:
            return {
                "ok": None,
                "detail": f"liste des modèles indisponible (HTTP {resp.status_code}) : capacité non vérifiée",
            }
        try:
            ids = {m.get("id") for m in resp.json().get("data", [])}
        except (ValueError, AttributeError):
            return {"ok": None, "detail": "réponse /models illisible : capacité non vérifiée"}
        if self.model in ids:
            return {"ok": True, "detail": f"modèle {self.model} disponible"}
        return {"ok": False, "detail": f"modèle {self.model} absent de la liste du fournisseur"}
