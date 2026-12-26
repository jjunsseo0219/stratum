"""Chat session persistence (JSONL) and plugin-backed streaming service for Stratum."""

from __future__ import annotations

import asyncio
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
        self._backend: Any = None

    def _get_backend(self, require_perm: str = "vault:read") -> Any:
        self.plugin_loader.require_permission(CHAT_PLUGIN_ID, require_perm)
        if self._backend is None:
            self._backend = _load_gemini_cli_backend()
        return self._backend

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
        if not self._is_plugin_enabled():
            return {
                "backend_id": CHAT_PLUGIN_ID,
                "display_name": "Gemini CLI",
                "available": False,
                "mode": "disabled",
                "detected_cli": None,
                "command": "",
                "extra_args": [],
                "model": "",
                "plugin_enabled": False,
            }
        info = dict(self._get_backend("vault:read").health())
        info["plugin_enabled"] = True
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
        # Validate against strict fixed allowlist even if plugin is currently disabled.
        allowed_cmds = {"", "gemini", "agy"}
        allowed_flags = {"--sandbox", "-s", "--output-format", "stream-json", "text"}
        model_re = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,63}$")
        allow_custom = os.environ.get("STRATUM_ALLOW_CUSTOM_CLI", "").strip() == "1"

        cmd = str(cli_command or "").strip()
        args = [str(a).strip() for a in (extra_args or []) if str(a).strip()]
        mod = str(model or "").strip()

        if "\x00" in cmd or "\r" in cmd or "\n" in cmd:
            raise ValueError("Invalid characters in cli_command")
        if not allow_custom and cmd.lower() not in allowed_cmds:
            raise ValueError("허용되지 않은 CLI 명령입니다. 'gemini' 또는 'agy'(경로 제외)만 허용됩니다.")
        if mod and not model_re.match(mod):
            raise ValueError("허용되지 않은 model 이름입니다 (선행 하이픈 및 특수문자 불가).")
        for arg in args:
            if "\x00" in arg or "\r" in arg or "\n" in arg:
                raise ValueError("Invalid characters in extra_args")
            if "{prompt}" in arg:
                raise ValueError("{prompt} 플레이스홀더는 보안상 허용되지 않습니다.")
            if not allow_custom and arg not in allowed_flags:
                raise ValueError(f"허용되지 않은 CLI 플래그입니다: {arg}")

        cfg_file = config.CHAT_CONFIG_FILE
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "cli_command": cmd,
            "extra_args": args,
            "model": mod,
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
        if self._backend is not None:
            self._backend.abort(session_id)
        return {"ok": True, "session_id": session_id}

    async def run_sandboxed_oneshot(
        self,
        session_id: str,
        prompt: str,
        context_chunks: list[dict[str, Any]],
        scope: ChatContextScope,
    ) -> str:
        """Public helper for internal plugins to run a sandboxed one-shot CLI query without private _backend access."""
        backend = self._get_backend("vault:read")
        health = backend.health()
        if health.get("mode") != "cli":
            return ""
        parts: list[str] = []
        async for ev in backend.stream_chat(
            session_id=session_id,
            prompt=prompt,
            context_chunks=context_chunks,
            scope=scope,
            history_messages=[],
        ):
            if ev.type == "token" and ev.delta:
                parts.append(ev.delta)
        return "".join(parts).strip()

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

        backend = self._get_backend("vault:read")

        sid = (session_id or "").strip()
        if not sid:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            sid = f"chat_{stamp}_{uuid.uuid4().hex[:8]}"
        fp = self._session_file(sid)

        history = await asyncio.to_thread(lambda: read_jsonl_events(fp) if fp.is_file() else [])
        user_msg = ChatMessage(
            id=f"msg_{uuid.uuid4().hex[:8]}",
            role="user",
            content=clean_prompt,
            created_at=_now_iso(),
        )
        await asyncio.to_thread(append_jsonl_event, fp, user_msg.to_dict())

        scope = ChatContextScope.from_dict(scope_raw or {})
        chunks, citations = await asyncio.to_thread(self.rag_adapter.retrieve_context, clean_prompt, scope)
        if len(citations) >= 2:
            try:
                await asyncio.to_thread(
                    self.rag_bridge.search_index.hebbian.record_co_citation,
                    [c.path for c in citations],
                )
            except Exception:
                pass
        health = await asyncio.to_thread(backend.health)
        mode = str(health.get("mode") or "rag-fallback")

        yield (
            "meta",
            {
                "session_id": sid,
                "backend_id": backend.backend_id,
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
            async for ev in backend.stream_chat(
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
        await asyncio.to_thread(append_jsonl_event, fp, assistant_msg.to_dict())
        yield (
            "done",
            {
                "session_id": sid,
                "message": assistant_msg.to_dict(),
                "aborted": aborted,
            },
        )
