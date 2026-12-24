"""Gemini / Antigravity CLI chat backend plugin with graceful local RAG fallback."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from typing import Any, AsyncIterator

from server import config
from server.chat_backend import ChatContextScope, ChatStreamEvent

DEFAULT_INSTALL_HINT = (
    "npm install -g @google/gemini-cli 실행 후 터미널에서 gemini 로그인, "
    "또는 설정에서 CLI 경로를 지정하세요."
)


class GeminiCliChatBackend:
    """Implements Stratum ChatBackend using agy/gemini CLI or local RAG fallback."""

    backend_id = "chat-gemini-cli"
    display_name = "Gemini CLI"

    def __init__(self) -> None:
        self._active_procs: dict[str, asyncio.subprocess.Process] = {}

    def _load_config(self) -> dict[str, Any]:
        cfg_file = config.CHAT_CONFIG_FILE
        defaults: dict[str, Any] = {
            "cli_command": "",
            "extra_args": [],
            "model": "",
        }
        if not cfg_file.is_file():
            return defaults
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return defaults
            extra = data.get("extra_args")
            return {
                "cli_command": str(data.get("cli_command") or "").strip(),
                "extra_args": [str(a) for a in extra] if isinstance(extra, list) else [],
                "model": str(data.get("model") or "").strip(),
            }
        except Exception:
            return defaults

    def _resolve_cli(self) -> tuple[str | None, dict[str, Any]]:
        cfg = self._load_config()
        env_cmd = os.environ.get("STRATUM_CHAT_CLI_CMD", "").strip()
        explicit = env_cmd or cfg["cli_command"]
        if explicit:
            found = explicit if Path(explicit).is_file() else shutil.which(explicit)
            return (found or explicit), cfg
        for candidate in ("gemini", "agy"):
            found = shutil.which(candidate)
            if found:
                return found, cfg
        return None, cfg

    def health(self) -> dict[str, Any]:
        cmd, cfg = self._resolve_cli()
        available = False
        if cmd:
            available = Path(cmd).is_file() or bool(shutil.which(cmd))
        return {
            "backend_id": self.backend_id,
            "display_name": self.display_name,
            "available": available,
            "mode": "cli" if available else "rag-fallback",
            "detected_cli": cmd if available else None,
            "command": cfg["cli_command"],
            "extra_args": cfg["extra_args"],
            "model": cfg["model"],
            "install_hint": DEFAULT_INSTALL_HINT,
        }

    def build_prompt(
        self,
        prompt: str,
        context_chunks: list[dict[str, Any]],
        history_messages: list[dict[str, Any]] | None = None,
    ) -> str:
        parts: list[str] = [
            "당신은 사용자의 로컬 위키(Stratum)를 참조해 답하는 지식 어시스턴트입니다.",
            "아래 참고 문서를 근거로 한국어로 간결하고 정확하게 답하고, 출처를 문장 끝에 [1], [2] 형식으로 인용하세요.",
        ]
        if context_chunks:
            ctx_lines = ["## 참고 문서"]
            for c in context_chunks:
                idx = c.get("index", 1)
                title = c.get("title", "")
                rel = c.get("path", "")
                sec = c.get("section", "")
                snip = str(c.get("snippet") or "").strip().replace("\r\n", "\n")
                header = f"[{idx}] {title} ({rel})" + (f" · {sec}" if sec else "")
                ctx_lines.append(f"{header}\n{snip}")
            parts.append("\n\n".join(ctx_lines))

        if history_messages:
            hist_lines = ["## 최근 대화 이력"]
            for m in history_messages[-6:]:
                role = "사용자" if m.get("role") == "user" else "어시스턴트"
                content = str(m.get("content") or "").strip()
                if content:
                    hist_lines.append(f"{role}: {content[:500]}")
            if len(hist_lines) > 1:
                parts.append("\n".join(hist_lines))

        parts.append(f"## 사용자 질문\n{prompt.strip()}")
        return "\n\n".join(parts)

    def _build_command_args(
        self,
        exe: str,
        full_prompt: str,
        extra_args: list[str],
        model: str,
    ) -> tuple[list[str], bool]:
        """Return (argv, use_stdin_for_prompt)."""
        use_stdin = False
        if any("{prompt}" in a for a in extra_args):
            args = [a.replace("{prompt}", full_prompt) for a in extra_args]
        else:
            stem = Path(exe).stem.lower()
            if stem == "gemini":
                args = [*extra_args, "-p", full_prompt, "--output-format", "stream-json"]
                if model:
                    args.extend(["-m", model])
            elif stem == "agy":
                args = [*extra_args, "-p", full_prompt]
                if model:
                    args.extend(["-m", model])
            else:
                args = list(extra_args)
                use_stdin = True

        if os.name == "nt" and exe.lower().endswith((".cmd", ".bat")):
            return ["cmd.exe", "/c", exe, *args], use_stdin
        return [exe, *args], use_stdin

    @staticmethod
    def _extract_stream_line(raw_line: str) -> ChatStreamEvent | None:
        line = raw_line.strip()
        if not line:
            return None
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            return ChatStreamEvent(type="token", delta=raw_line)

        if not isinstance(obj, dict):
            return ChatStreamEvent(type="token", delta=str(obj))

        ev_type = str(obj.get("event") or obj.get("type") or "").lower()
        if ev_type == "error" or obj.get("error"):
            err_val = obj.get("error") or obj.get("message") or "CLI 실행 오류"
            return ChatStreamEvent(type="error", error=str(err_val))

        if ev_type in ("result", "done") and not any(k in obj for k in ("delta", "text", "content", "response")):
            return None

        role = str(obj.get("role") or "").lower()
        if ev_type == "message" and role == "user":
            return None

        for key in ("delta", "text", "content", "response"):
            val = obj.get(key)
            if isinstance(val, str) and val:
                return ChatStreamEvent(type="token", delta=val)
            if isinstance(val, dict) and isinstance(val.get("text"), str) and val["text"]:
                return ChatStreamEvent(type="token", delta=val["text"])

        return None

    async def _stream_rag_fallback(
        self,
        prompt: str,
        context_chunks: list[dict[str, Any]],
    ) -> AsyncIterator[ChatStreamEvent]:
        if context_chunks:
            lines: list[str] = [
                f"로컬 RAG 검색으로 **\"{prompt.strip()}\"** 관련 문서 {len(context_chunks)}건을 찾았습니다.\n\n"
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
            lines.append(
                f"\n> 현재 AI CLI(`gemini`/`agy`)가 연결되지 않아 **로컬 RAG 요약 모드**로 표시 중입니다. "
                f"설정(Ctrl+,)에서 CLI를 연결하면 LLM 답변을 스트리밍합니다. ({DEFAULT_INSTALL_HINT})"
            )
            full_text = "".join(lines)
        else:
            full_text = (
                f"**\"{prompt.strip()}\"**에 대해 일치하는 볼트 문서를 찾지 못했습니다.\n\n"
                f"> 다른 키워드나 `@` 멘션으로 노트를 지정해 보세요. "
                f"AI CLI 연결 안내: {DEFAULT_INSTALL_HINT}"
            )

        chunk_size = 48
        for i in range(0, len(full_text), chunk_size):
            yield ChatStreamEvent(type="token", delta=full_text[i : i + chunk_size])
            await asyncio.sleep(0.01)

    async def stream_chat(
        self,
        session_id: str,
        prompt: str,
        context_chunks: list[dict[str, Any]],
        scope: ChatContextScope,
        history_messages: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[ChatStreamEvent]:
        info = self.health()
        if not info["available"] or not info["detected_cli"]:
            async for ev in self._stream_rag_fallback(prompt, context_chunks):
                yield ev
            return

        exe = str(info["detected_cli"])
        full_prompt = self.build_prompt(prompt, context_chunks, history_messages)
        argv, use_stdin = self._build_command_args(exe, full_prompt, info["extra_args"], info["model"])
        env = {
            **os.environ,
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        }

        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE if use_stdin else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            self._active_procs[session_id] = proc

            if use_stdin and proc.stdin is not None:
                proc.stdin.write(full_prompt.encode("utf-8"))
                await proc.stdin.drain()
                proc.stdin.close()

            assert proc.stdout is not None
            emitted_any = False
            while True:
                raw_bytes = await proc.stdout.readline()
                if not raw_bytes:
                    break
                decoded = raw_bytes.decode("utf-8", errors="replace")
                ev = self._extract_stream_line(decoded)
                if ev is not None:
                    if ev.type == "token":
                        emitted_any = True
                    yield ev

            rc = await proc.wait()
            if rc != 0 and not emitted_any:
                stderr_text = ""
                if proc.stderr is not None:
                    stderr_text = (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                yield ChatStreamEvent(
                    type="error",
                    error=stderr_text or f"CLI 프로세스가 비정상 종료되었습니다 (code={rc}).",
                )
        except asyncio.CancelledError:
            self.abort(session_id)
            raise
        except Exception as exc:
            yield ChatStreamEvent(type="error", error=f"CLI 실행 실패: {exc}")
        finally:
            self._active_procs.pop(session_id, None)

    def abort(self, session_id: str) -> None:
        proc = self._active_procs.pop(session_id, None)
        if not proc or proc.returncode is not None:
            return
        try:
            proc.terminate()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
