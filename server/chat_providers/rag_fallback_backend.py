"""Zero-model local RAG summary fallback chat backend."""

from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator

from ..chat_backend import ChatContextScope, ChatStreamEvent
from . import normalize_lang


class RagFallbackChatBackend:
    """Streams cited local RAG summaries with zero external LLM calls."""

    backend_id = "rag-fallback"
    display_name = "Local RAG Summary"

    def health(self) -> dict[str, Any]:
        return {
            "backend_id": self.backend_id,
            "display_name": self.display_name,
            "provider": "rag-fallback",
            "available": True,
            "mode": "rag-fallback",
            "base_url": "",
            "model": "",
            "has_api_key": False,
            "detected_cli": None,
            "command": "",
            "extra_args": [],
            "install_hint": "",
            "plugin_enabled": True,
        }

    async def test_connection(self) -> dict[str, Any]:
        return {
            "ok": True,
            "provider": "rag-fallback",
            "mode": "rag-fallback",
            "detail": "Local zero-model RAG summary mode is ready.",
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
        _ = (session_id, scope, history_messages)
        is_ko = normalize_lang(lang) == "ko"
        q = prompt.strip()
        if context_chunks:
            if is_ko:
                lines: list[str] = [
                    f'로컬 RAG 검색으로 **"{q}"** 관련 문서 {len(context_chunks)}건을 찾았습니다.\n\n'
                ]
            else:
                noun = "note" if len(context_chunks) == 1 else "notes"
                lines = [
                    f'Local RAG search found **{len(context_chunks)} {noun}** related to **"{q}"**.\n\n'
                ]
            for c in context_chunks:
                idx = c.get("index", 1)
                title = str(c.get("title") or c.get("path") or "")
                sec = str(c.get("section") or "").strip()
                snip = str(c.get("snippet") or "").strip().replace("\r\n", " ").replace("\n", " ")
                if len(snip) > 180:
                    snip = snip[:180] + "…"
                sec_label = f" · {sec}" if sec else ""
                lines.append(f"- **{title}**{sec_label} [{idx}]\n  {snip}\n")
            if is_ko:
                lines.append(
                    "\n> 현재 외부 LLM이 연결되지 않아 **로컬 RAG 요약 모드**로 표시 중입니다. "
                    "설정(Ctrl+,) → 자동화·AI에서 Ollama, OpenAI 호환 API, Anthropic 또는 CLI를 연결할 수 있습니다."
                )
            else:
                lines.append(
                    "\n> Showing results in **Local RAG Summary Mode** because no external LLM is connected. "
                    "Connect Ollama, an OpenAI-compatible API, Anthropic, or a CLI in Settings (Ctrl+,) → Automation & AI."
                )
            full_text = "".join(lines)
        elif is_ko:
            full_text = (
                f'**"{q}"**에 대해 일치하는 볼트 문서를 찾지 못했습니다.\n\n'
                "> 다른 키워드나 `@` 멘션으로 노트를 지정해 보세요."
            )
        else:
            full_text = (
                f'No matching vault notes were found for **"{q}"**.\n\n'
                "> Try different keywords or use `@` mentions to target specific notes."
            )

        chunk_size = 48
        for i in range(0, len(full_text), chunk_size):
            yield ChatStreamEvent(type="token", delta=full_text[i : i + chunk_size])
            await asyncio.sleep(0.01)

    def abort(self, session_id: str) -> None:
        _ = session_id
