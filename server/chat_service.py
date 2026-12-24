"""Chat session persistence (JSONL) and plugin-backed streaming service for Stratum."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator

from . import config
from .chat_backend import (
    ChatContextScope,
    ChatMessage,
    RagContextAdapter,
    append_jsonl_event,
    read_jsonl_events,
)
from .plugin_loader import PluginLoader
from .rag_bridge import RagBridge

SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{3,64}$")
CHAT_PLUGIN_ID = "chat-gemini-cli"


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _load_gemini_cli_backend() -> Any:
    backend_file = config.PROJECT_ROOT / "plugins" / CHAT_PLUGIN_ID / "worker" / "backend.py"
    spec = importlib.util.spec_from_file_location("stratum_chat_gemini_cli_backend", str(backend_file))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load chat backend plugin: {backend_file}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.GeminiCliChatBackend()


class ChatService:
    """Coordinates chat-gemini-cli plugin, RAG citation retrieval, and JSONL session storage."""

    def __init__(self, rag_bridge: RagBridge, plugin_loader: PluginLoader) -> None:
        self.rag_bridge = rag_bridge
        self.plugin_loader = plugin_loader
        self.rag_adapter = RagContextAdapter(rag_bridge)
        self._backend = _load_gemini_cli_backend()

    def _session_file(self, session_id: str) -> Path:
        if not SESSION_ID_RE.match(session_id):
            raise ValueError("Invalid session_id")
        chat_dir = config.CHAT_DIR
        fp = (chat_dir / f"{session_id}.jsonl").resolve()
        try:
            fp.relative_to(chat_dir.resolve())
        except ValueError as exc:
            raise ValueError("Invalid session path") from exc
        return fp

    def _is_plugin_enabled(self) -> bool:
        try:
            p = self.plugin_loader.get_plugin(CHAT_PLUGIN_ID)
            return bool(p.get("valid") and p.get("enabled"))
        except FileNotFoundError:
            return False

    def health(self) -> dict[str, Any]:
        info = dict(self._backend.health())
        info["plugin_enabled"] = self._is_plugin_enabled()
        return info

    def get_config(self) -> dict[str, Any]:
        h = self.health()
        return {
            "cli_command": h.get("command", ""),
            "extra_args": h.get("extra_args", []),
            "model": h.get("model", ""),
        }

    def update_config(
        self,
        cli_command: str = "",
        extra_args: list[str] | None = None,
        model: str = "",
    ) -> dict[str, Any]:
        cfg_file = config.CHAT_CONFIG_FILE
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "cli_command": str(cli_command or "").strip(),
            "extra_args": [str(a) for a in (extra_args or []) if str(a) != ""],
            "model": str(model or "").strip(),
        }
        tmp = cfg_file.with_suffix(cfg_file.suffix + ".tmp_stratum")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
        os.replace(tmp, cfg_file)
        return self.health()

    def list_sessions(self) -> list[dict[str, Any]]:
        chat_dir = config.CHAT_DIR
        if not chat_dir.is_dir():
            return []
        sessions: list[dict[str, Any]] = []
        for fp in chat_dir.glob("*.jsonl"):
            sid = fp.stem
            if not SESSION_ID_RE.match(sid):
                continue
            try:
                events = read_jsonl_events(fp)
            except Exception:
                continue
            if not events:
                continue
            first_user = next((str(e.get("content") or "") for e in events if e.get("role") == "user"), "")
            title = (first_user.strip().splitlines()[0] if first_user.strip() else sid)[:48]
            updated_at = str(events[-1].get("created_at") or "")
            sessions.append({
                "id": sid,
                "title": title,
                "message_count": len(events),
                "updated_at": updated_at,
                "mtime": fp.stat().st_mtime,
            })
        sessions.sort(key=lambda s: s["mtime"], reverse=True)
        return sessions

    def get_session_messages(self, session_id: str) -> list[dict[str, Any]]:
        fp = self._session_file(session_id)
        if not fp.is_file():
            raise FileNotFoundError(f"Session not found: {session_id}")
        return read_jsonl_events(fp)

    def delete_session(self, session_id: str) -> dict[str, Any]:
        fp = self._session_file(session_id)
        if not fp.is_file():
            raise FileNotFoundError(f"Session not found: {session_id}")
        fp.unlink()
        return {"ok": True, "id": session_id}

    def abort(self, session_id: str) -> dict[str, Any]:
        self._backend.abort(session_id)
        return {"ok": True, "session_id": session_id}

    async def stream_turn(
        self,
        session_id: str,
        prompt: str,
        scope_raw: dict[str, Any] | None = None,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            yield ("error", {"error": "질문이 비어 있습니다."})
            return

        if not self._is_plugin_enabled():
            yield ("error", {"error": "chat-gemini-cli 플러그인이 비활성화되어 있습니다. 설정에서 활성화하세요."})
            return

        sid = (session_id or "").strip()
        if not sid:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            sid = f"chat_{stamp}_{uuid.uuid4().hex[:8]}"
        fp = self._session_file(sid)

        history = read_jsonl_events(fp) if fp.is_file() else []
        user_msg = ChatMessage(
            id=f"msg_{uuid.uuid4().hex[:8]}",
            role="user",
            content=clean_prompt,
            created_at=_now_iso(),
        )
        append_jsonl_event(fp, user_msg.to_dict())

        scope = ChatContextScope.from_dict(scope_raw or {})
        chunks, citations = self.rag_adapter.retrieve_context(clean_prompt, scope)
        health = self._backend.health()
        mode = str(health.get("mode") or "rag-fallback")

        yield (
            "meta",
            {
                "session_id": sid,
                "backend_id": self._backend.backend_id,
                "mode": mode,
                "citation_count": len(citations),
                "user_message": user_msg.to_dict(),
            },
        )
        for cit in citations:
            yield ("citation", cit.to_dict())

        parts: list[str] = []
        aborted = False
        error_msg = ""
        try:
            async for ev in self._backend.stream_chat(
                session_id=sid,
                prompt=clean_prompt,
                context_chunks=chunks,
                scope=scope,
                history_messages=history,
            ):
                if ev.type == "token" and ev.delta:
                    parts.append(ev.delta)
                    yield ("token", {"delta": ev.delta})
                elif ev.type == "error" and ev.error:
                    error_msg = ev.error
                    yield ("error", {"error": ev.error})
        except Exception as exc:
            error_msg = str(exc)
            yield ("error", {"error": error_msg})

        full_text = "".join(parts).strip()
        if not full_text and error_msg:
            full_text = f"⚠️ 오류: {error_msg}"

        assistant_msg = ChatMessage(
            id=f"msg_{uuid.uuid4().hex[:8]}",
            role="assistant",
            content=full_text,
            created_at=_now_iso(),
            citations=citations,
            metadata={"mode": mode, "aborted": aborted, "error": error_msg},
        )
        append_jsonl_event(fp, assistant_msg.to_dict())
        yield (
            "done",
            {
                "session_id": sid,
                "message": assistant_msg.to_dict(),
                "aborted": aborted,
            },
        )
