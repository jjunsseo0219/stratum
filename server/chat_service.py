"""Chat session persistence (JSONL) and pluggable multi-provider streaming service for Stratum."""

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
from .chat_providers import VALID_CHAT_PROVIDERS, normalize_lang, validate_base_url
from .chat_providers.anthropic_backend import AnthropicChatBackend
from .chat_providers.ollama_backend import OllamaChatBackend
from .chat_providers.openai_compat_backend import OpenAICompatChatBackend
from .chat_providers.rag_fallback_backend import RagFallbackChatBackend
from .plugin_loader import PluginLoader
from .rag_bridge import RagBridge

SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{3,64}$")
CHAT_PLUGIN_ID = "chat-gemini-cli"
ALLOWED_CLI_COMMANDS = frozenset({"", "gemini", "agy", "claude", "codex"})
ALLOWED_CLI_FLAGS = frozenset({"--sandbox", "-s", "--output-format", "stream-json", "text", "--verbose"})
MODEL_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,63}$")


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
    """Coordinates pluggable chat providers (RAG, Ollama, OpenAI-compat, Anthropic, CLI) and JSONL sessions."""

    def __init__(self, rag_bridge: RagBridge, plugin_loader: PluginLoader) -> None:
        self.rag_bridge = rag_bridge
        self.plugin_loader = plugin_loader
        self.rag_adapter = RagContextAdapter(rag_bridge)
        self._backend: Any = None
        self._active_backends: dict[str, Any] = {}

    def _get_backend(self, require_perm: str = "vault:read") -> Any:
        self.plugin_loader.require_permission(CHAT_PLUGIN_ID, require_perm)
        if self._backend is None:
            self._backend = _load_gemini_cli_backend()
        return self._backend

    def _read_raw_config(self) -> dict[str, Any]:
        defaults: dict[str, Any] = {
            "provider": "cli",
            "base_url": "",
            "model": "",
            "api_key": "",
            "cli_command": "",
            "extra_args": [],
        }
        cfg_file = config.CHAT_CONFIG_FILE
        if not cfg_file.is_file():
            return defaults
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return defaults
            prov = str(data.get("provider") or "cli").strip().lower()
            if prov not in VALID_CHAT_PROVIDERS:
                prov = "cli"
            extra = data.get("extra_args")
            return {
                "provider": prov,
                "base_url": str(data.get("base_url") or "").strip(),
                "model": str(data.get("model") or "").strip(),
                "api_key": str(data.get("api_key") or "").strip(),
                "cli_command": str(data.get("cli_command") or "").strip(),
                "extra_args": [str(a).strip() for a in extra if str(a).strip()] if isinstance(extra, list) else [],
            }
        except Exception:
            return defaults

    def _build_provider_backend(self, cfg: dict[str, Any]) -> Any:
        provider = str(cfg.get("provider") or "cli")
        if provider == "rag-fallback":
            return RagFallbackChatBackend()
        if provider == "ollama":
            return OllamaChatBackend(base_url=cfg.get("base_url", ""), model=cfg.get("model", ""))
        if provider == "openai-compatible":
            return OpenAICompatChatBackend(
                base_url=cfg.get("base_url", ""),
                model=cfg.get("model", ""),
                api_key=cfg.get("api_key", ""),
            )
        if provider == "anthropic":
            return AnthropicChatBackend(
                base_url=cfg.get("base_url", ""),
                model=cfg.get("model", ""),
                api_key=cfg.get("api_key", ""),
            )
        return self._get_backend("vault:read")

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
        cfg = self._read_raw_config()
        provider = cfg["provider"]
        has_api_key = bool(cfg.get("api_key"))

        if provider != "cli":
            backend = self._build_provider_backend(cfg)
            info = dict(backend.health())
            info["provider"] = provider
            info["has_api_key"] = has_api_key
            info["command"] = cfg["cli_command"]
            info["extra_args"] = cfg["extra_args"]
            info["plugin_enabled"] = True
            return info

        if not self._is_plugin_enabled():
            return {
                "backend_id": CHAT_PLUGIN_ID,
                "display_name": "AI CLI",
                "provider": "cli",
                "available": False,
                "mode": "disabled",
                "base_url": cfg["base_url"],
                "detected_cli": None,
                "command": cfg["cli_command"],
                "extra_args": cfg["extra_args"],
                "model": cfg["model"],
                "has_api_key": has_api_key,
                "install_hint": "Enable chat-gemini-cli plugin in Settings → Plugins or switch to Ollama / API.",
                "plugin_enabled": False,
            }
        info = dict(self._get_backend("vault:read").health())
        info["provider"] = "cli"
        info["base_url"] = cfg["base_url"]
        info["has_api_key"] = has_api_key
        info["plugin_enabled"] = True
        return info

    async def test_connection(self) -> dict[str, Any]:
        cfg = self._read_raw_config()
        provider = cfg["provider"]
        if provider == "cli":
            if not self._is_plugin_enabled():
                return {
                    "ok": False,
                    "provider": "cli",
                    "mode": "disabled",
                    "detail": "chat-gemini-cli plugin is disabled.",
                }
            h = await asyncio.to_thread(self.health)
            if h.get("mode") == "cli" and h.get("detected_cli"):
                return {
                    "ok": True,
                    "provider": "cli",
                    "mode": "cli",
                    "detail": f"Detected CLI: {h['detected_cli']}",
                }
            return {
                "ok": False,
                "provider": "cli",
                "mode": str(h.get("mode") or "rag-fallback"),
                "detail": str(h.get("install_hint") or "No supported CLI detected."),
            }

        backend = self._build_provider_backend(cfg)
        return await backend.test_connection()

    def get_config(self) -> dict[str, Any]:
        h = self.health()
        return {
            "provider": h.get("provider", "cli"),
            "base_url": h.get("base_url", ""),
            "has_api_key": bool(h.get("has_api_key")),
            "cli_command": h.get("command", ""),
            "extra_args": h.get("extra_args", []),
            "model": h.get("model", ""),
        }

    def update_config(
        self,
        cli_command: str = "",
        extra_args: list[str] | None = None,
        model: str = "",
        *,
        provider: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        clear_api_key: bool = False,
    ) -> dict[str, Any]:
        existing = self._read_raw_config()
        next_provider = (provider if provider is not None else existing["provider"]).strip().lower()
        if next_provider not in VALID_CHAT_PROVIDERS:
            raise ValueError(
                f"Invalid provider '{next_provider}'. Allowed: {', '.join(VALID_CHAT_PROVIDERS)}"
            )

        allow_custom = os.environ.get("STRATUM_ALLOW_CUSTOM_CLI", "").strip() == "1"
        cmd = str(cli_command if cli_command is not None else "").strip()
        args = [str(a).strip() for a in (extra_args or []) if str(a).strip()]
        mod = str(model if model is not None else "").strip()

        if "\x00" in cmd or "\r" in cmd or "\n" in cmd:
            raise ValueError("Invalid characters in cli_command")
        if not allow_custom and cmd.lower() not in ALLOWED_CLI_COMMANDS:
            raise ValueError(
                "Disallowed CLI command. Only 'gemini', 'agy', 'claude', or 'codex' (without paths) are allowed."
            )
        if mod and not MODEL_NAME_RE.match(mod):
            raise ValueError("Invalid model name (leading hyphens and special characters are not allowed).")
        for arg in args:
            if "\x00" in arg or "\r" in arg or "\n" in arg:
                raise ValueError("Invalid characters in extra_args")
            if "{prompt}" in arg:
                raise ValueError("The {prompt} placeholder is not allowed for security reasons.")
            if not allow_custom and arg not in ALLOWED_CLI_FLAGS:
                raise ValueError(f"Disallowed CLI flag: {arg}")

        raw_base_url = base_url if base_url is not None else existing["base_url"]
        next_base_url = validate_base_url(raw_base_url)

        if clear_api_key:
            next_api_key = ""
        elif api_key is not None and str(api_key).strip():
            next_api_key = str(api_key).strip()
        else:
            next_api_key = existing["api_key"]

        cfg_file = config.CHAT_CONFIG_FILE
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "provider": next_provider,
            "base_url": next_base_url,
            "model": mod,
            "api_key": next_api_key,
            "cli_command": cmd,
            "extra_args": args,
        }
        tmp = cfg_file.with_suffix(cfg_file.suffix + ".tmp_stratum")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
        os.replace(tmp, cfg_file)
        try:
            os.chmod(cfg_file, 0o600)
        except OSError:
            pass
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
        active = self._active_backends.pop(session_id, None)
        if active is not None:
            active.abort(session_id)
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
        *,
        lang: str = "en",
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            yield ("error", {"error": "Prompt is empty."})
            return

        cfg = self._read_raw_config()
        provider = cfg["provider"]
        if provider == "cli" and not self._is_plugin_enabled():
            yield ("error", {"error": "chat-gemini-cli plugin is disabled. Enable it in Settings."})
            return

        backend = self._build_provider_backend(cfg)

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
        norm_lang = normalize_lang(lang)

        yield (
            "meta",
            {
                "session_id": sid,
                "backend_id": backend.backend_id,
                "provider": provider,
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
        self._active_backends[sid] = backend
        try:
            async for ev in backend.stream_chat(
                session_id=sid,
                prompt=clean_prompt,
                context_chunks=chunks,
                scope=scope,
                history_messages=history,
                lang=norm_lang,
            ):
                if ev.type == "token" and ev.delta:
                    parts.append(ev.delta)
                    yield ("token", {"delta": ev.delta})
                elif ev.type == "error" and ev.error:
                    error_msg = ev.error
                    yield ("error", {"error": ev.error})
        except asyncio.CancelledError:
            aborted = True
            raise
        except Exception as exc:
            error_msg = str(exc)
            yield ("error", {"error": error_msg})
        finally:
            self._active_backends.pop(sid, None)

        full_text = "".join(parts).strip()
        if not full_text and error_msg:
            full_text = f"⚠️ Error: {error_msg}"

        assistant_msg = ChatMessage(
            id=f"msg_{uuid.uuid4().hex[:8]}",
            role="assistant",
            content=full_text,
            created_at=_now_iso(),
            citations=citations,
            metadata={"mode": mode, "provider": provider, "aborted": aborted, "error": error_msg},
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
