"""OpenAI-compatible SSE streaming chat backend (OpenAI, OpenRouter, LM Studio, vLLM, Gemini)."""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

import httpx

from ..chat_backend import ChatContextScope, ChatStreamEvent
from . import build_chat_messages, validate_base_url

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"


class OpenAICompatChatBackend:
    """Streams chat completions from any OpenAI-compatible /chat/completions endpoint."""

    backend_id = "openai-compatible"
    display_name = "OpenAI-Compatible API"

    def __init__(self, base_url: str = "", model: str = "", api_key: str = "") -> None:
        self.base_url = validate_base_url(base_url) or DEFAULT_OPENAI_BASE_URL
        self.model = (model or "").strip() or DEFAULT_OPENAI_MODEL
        self._api_key = (api_key or "").strip()
        self._abort_events: dict[str, asyncio.Event] = {}

    def _endpoint(self, suffix: str) -> str:
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/{suffix.lstrip('/')}"
        return f"{self.base_url}/v1/{suffix.lstrip('/')}"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def health(self) -> dict[str, Any]:
        return {
            "backend_id": self.backend_id,
            "display_name": self.display_name,
            "provider": "openai-compatible",
            "available": bool(self.base_url),
            "mode": "openai-compatible",
            "base_url": self.base_url,
            "model": self.model,
            "has_api_key": bool(self._api_key),
            "detected_cli": None,
            "command": "",
            "extra_args": [],
            "install_hint": "Configure Base URL, model name, and optional API key in Settings.",
            "plugin_enabled": True,
        }

    async def test_connection(self) -> dict[str, Any]:
        url = self._endpoint("models")
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code >= 400:
                    return {
                        "ok": False,
                        "provider": "openai-compatible",
                        "mode": "openai-compatible",
                        "detail": f"API HTTP {resp.status_code}: {resp.text[:160]}",
                    }
                data = resp.json()
                items = data.get("data") if isinstance(data, dict) else []
                count = len(items) if isinstance(items, list) else 0
                return {
                    "ok": True,
                    "provider": "openai-compatible",
                    "mode": "openai-compatible",
                    "detail": f"Connected to OpenAI-compatible API ({count} models listed).",
                }
        except Exception as exc:
            return {
                "ok": False,
                "provider": "openai-compatible",
                "mode": "openai-compatible",
                "detail": f"Connection failed: {exc}",
            }

    async def stream_chat(
        self,
        session_id: str,
        prompt: str,
        context_chunks: list[dict[str, Any]],
        scope: ChatContextScope,
        history_messages: list[dict[str, Any]] | None = None,
        lang: str = "en",
    ) -> AsyncIterator[ChatStreamEvent]:
        _ = scope
        sys_prompt, msgs = build_chat_messages(prompt, context_chunks, history_messages, lang=lang)
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": sys_prompt}, *msgs],
            "stream": True,
        }
        abort_ev = asyncio.Event()
        self._abort_events[session_id] = abort_ev
        url = self._endpoint("chat/completions")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, read=120.0)) as client:
                async with client.stream("POST", url, json=payload, headers=self._headers()) as resp:
                    if resp.status_code >= 400:
                        body = (await resp.aread()).decode("utf-8", errors="replace").strip()
                        yield ChatStreamEvent(
                            type="error",
                            error=f"OpenAI-compatible HTTP {resp.status_code}: {body[:240] or resp.reason_phrase}",
                        )
                        return
                    async for raw_line in resp.aiter_lines():
                        if abort_ev.is_set():
                            break
                        line = raw_line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            obj = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(obj, dict):
                            continue
                        if obj.get("error"):
                            err = obj["error"]
                            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                            yield ChatStreamEvent(type="error", error=str(msg))
                            return
                        choices = obj.get("choices")
                        if not isinstance(choices, list) or not choices:
                            continue
                        choice0 = choices[0]
                        if not isinstance(choice0, dict):
                            continue
                        delta_obj = choice0.get("delta") or choice0.get("message")
                        if isinstance(delta_obj, dict):
                            content = delta_obj.get("content")
                            if isinstance(content, str) and content:
                                yield ChatStreamEvent(type="token", delta=content)
        except asyncio.CancelledError:
            abort_ev.set()
            raise
        except Exception as exc:
            yield ChatStreamEvent(type="error", error=f"OpenAI-compatible request failed: {exc}")
        finally:
            self._abort_events.pop(session_id, None)

    def abort(self, session_id: str) -> None:
        ev = self._abort_events.get(session_id)
        if ev is not None:
            ev.set()
