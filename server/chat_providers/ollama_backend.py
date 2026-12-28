"""Ollama local HTTP NDJSON streaming chat backend."""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

import httpx

from ..chat_backend import ChatContextScope, ChatStreamEvent
from . import build_chat_messages, validate_base_url

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = "llama3.1"


class OllamaChatBackend:
    """Streams chat completions from a local or remote Ollama server."""

    backend_id = "ollama"
    display_name = "Ollama"

    def __init__(self, base_url: str = "", model: str = "") -> None:
        self.base_url = validate_base_url(base_url) or DEFAULT_OLLAMA_BASE_URL
        self.model = (model or "").strip() or DEFAULT_OLLAMA_MODEL
        self._abort_events: dict[str, asyncio.Event] = {}

    def health(self) -> dict[str, Any]:
        return {
            "backend_id": self.backend_id,
            "display_name": self.display_name,
            "provider": "ollama",
            "available": True,
            "mode": "ollama",
            "base_url": self.base_url,
            "model": self.model,
            "has_api_key": False,
            "detected_cli": None,
            "command": "",
            "extra_args": [],
            "install_hint": "Install Ollama from https://ollama.com and pull a model (e.g. ollama pull llama3.1).",
            "plugin_enabled": True,
        }

    async def test_connection(self) -> dict[str, Any]:
        url = f"{self.base_url}/api/tags"
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                resp = await client.get(url)
                if resp.status_code >= 400:
                    return {
                        "ok": False,
                        "provider": "ollama",
                        "mode": "ollama",
                        "detail": f"Ollama HTTP {resp.status_code}: {resp.text[:160]}",
                    }
                data = resp.json()
                models = data.get("models") if isinstance(data, dict) else []
                count = len(models) if isinstance(models, list) else 0
                return {
                    "ok": True,
                    "provider": "ollama",
                    "mode": "ollama",
                    "detail": f"Connected to Ollama ({count} models available).",
                }
        except Exception as exc:
            return {
                "ok": False,
                "provider": "ollama",
                "mode": "ollama",
                "detail": f"Could not reach Ollama at {self.base_url}: {exc}",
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
        url = f"{self.base_url}/api/chat"
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, read=120.0)) as client:
                async with client.stream("POST", url, json=payload) as resp:
                    if resp.status_code >= 400:
                        body = (await resp.aread()).decode("utf-8", errors="replace").strip()
                        yield ChatStreamEvent(
                            type="error",
                            error=f"Ollama HTTP {resp.status_code}: {body[:240] or resp.reason_phrase}",
                        )
                        return
                    async for raw_line in resp.aiter_lines():
                        if abort_ev.is_set():
                            break
                        line = raw_line.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(obj, dict):
                            continue
                        if obj.get("error"):
                            yield ChatStreamEvent(type="error", error=str(obj["error"]))
                            return
                        msg = obj.get("message")
                        delta = ""
                        if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                            delta = msg["content"]
                        elif isinstance(obj.get("response"), str):
                            delta = obj["response"]
                        if delta:
                            yield ChatStreamEvent(type="token", delta=delta)
                        if obj.get("done"):
                            break
        except asyncio.CancelledError:
            abort_ev.set()
            raise
        except Exception as exc:
            yield ChatStreamEvent(type="error", error=f"Ollama request failed: {exc}")
        finally:
            self._abort_events.pop(session_id, None)

    def abort(self, session_id: str) -> None:
        ev = self._abort_events.get(session_id)
        if ev is not None:
            ev.set()
