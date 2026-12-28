"""Anthropic Messages API SSE streaming chat backend."""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

import httpx

from ..chat_backend import ChatContextScope, ChatStreamEvent
from . import build_chat_messages, validate_base_url

DEFAULT_ANTHROPIC_BASE_URL = "https://api.anthropic.com"
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-20250514"
ANTHROPIC_API_VERSION = "2023-06-01"


class AnthropicChatBackend:
    """Streams chat completions from the Anthropic Messages API."""

    backend_id = "anthropic"
    display_name = "Anthropic Claude"

    def __init__(self, base_url: str = "", model: str = "", api_key: str = "") -> None:
        self.base_url = validate_base_url(base_url) or DEFAULT_ANTHROPIC_BASE_URL
        self.model = (model or "").strip() or DEFAULT_ANTHROPIC_MODEL
        self._api_key = (api_key or "").strip()
        self._abort_events: dict[str, asyncio.Event] = {}

    def _headers(self, *, stream: bool = True) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
            "x-api-key": self._api_key,
            "anthropic-version": ANTHROPIC_API_VERSION,
        }

    def health(self) -> dict[str, Any]:
        return {
            "backend_id": self.backend_id,
            "display_name": self.display_name,
            "provider": "anthropic",
            "available": bool(self._api_key),
            "mode": "anthropic",
            "base_url": self.base_url,
            "model": self.model,
            "has_api_key": bool(self._api_key),
            "detected_cli": None,
            "command": "",
            "extra_args": [],
            "install_hint": "Enter an Anthropic API key in Settings → Automation & AI.",
            "plugin_enabled": True,
        }

    async def test_connection(self) -> dict[str, Any]:
        if not self._api_key:
            return {
                "ok": False,
                "provider": "anthropic",
                "mode": "anthropic",
                "detail": "Anthropic API key is required.",
            }
        url = f"{self.base_url}/v1/models"
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, headers=self._headers(stream=False))
                if resp.status_code >= 400:
                    return {
                        "ok": False,
                        "provider": "anthropic",
                        "mode": "anthropic",
                        "detail": f"Anthropic HTTP {resp.status_code}: {resp.text[:160]}",
                    }
                data = resp.json()
                items = data.get("data") if isinstance(data, dict) else []
                count = len(items) if isinstance(items, list) else 0
                return {
                    "ok": True,
                    "provider": "anthropic",
                    "mode": "anthropic",
                    "detail": f"Connected to Anthropic API ({count} models listed).",
                }
        except Exception as exc:
            return {
                "ok": False,
                "provider": "anthropic",
                "mode": "anthropic",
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
        if not self._api_key:
            yield ChatStreamEvent(type="error", error="Anthropic API key is not configured.")
            return
        sys_prompt, msgs = build_chat_messages(prompt, context_chunks, history_messages, lang=lang)
        payload = {
            "model": self.model,
            "max_tokens": 4096,
            "system": sys_prompt,
            "messages": msgs,
            "stream": True,
        }
        abort_ev = asyncio.Event()
        self._abort_events[session_id] = abort_ev
        url = f"{self.base_url}/v1/messages"
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, read=120.0)) as client:
                async with client.stream("POST", url, json=payload, headers=self._headers(stream=True)) as resp:
                    if resp.status_code >= 400:
                        body = (await resp.aread()).decode("utf-8", errors="replace").strip()
                        yield ChatStreamEvent(
                            type="error",
                            error=f"Anthropic HTTP {resp.status_code}: {body[:240] or resp.reason_phrase}",
                        )
                        return
                    async for raw_line in resp.aiter_lines():
                        if abort_ev.is_set():
                            break
                        line = raw_line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if not data_str or data_str == "[DONE]":
                            continue
                        try:
                            obj = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(obj, dict):
                            continue
                        ev_type = str(obj.get("type") or "")
                        if ev_type == "error":
                            err = obj.get("error")
                            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                            yield ChatStreamEvent(type="error", error=str(msg))
                            return
                        if ev_type == "content_block_delta":
                            delta = obj.get("delta")
                            if isinstance(delta, dict) and delta.get("type") == "text_delta":
                                text = delta.get("text")
                                if isinstance(text, str) and text:
                                    yield ChatStreamEvent(type="token", delta=text)
        except asyncio.CancelledError:
            abort_ev.set()
            raise
        except Exception as exc:
            yield ChatStreamEvent(type="error", error=f"Anthropic request failed: {exc}")
        finally:
            self._abort_events.pop(session_id, None)

    def abort(self, session_id: str) -> None:
        ev = self._abort_events.get(session_id)
        if ev is not None:
            ev.set()
