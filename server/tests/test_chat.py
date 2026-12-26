"""Isolated tests for Phase 1-B chat-gemini-cli plugin, RAG context adapter, and SSE chat API."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.replace("\r\n", "\n").split("\n\n"):
        if not block.strip():
            continue
        ev_name = "message"
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if data_lines:
            events.append((ev_name, json.loads("\n".join(data_lines))))
    return events


class TestChatPhase1B(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_vault = tempfile.TemporaryDirectory()
        self.tmp_app_data = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp_vault.name)
        self.app_data = Path(self.tmp_app_data.name)

        (self.vault / "프로젝트").mkdir(parents=True)
        (self.vault / "내신").mkdir(parents=True)
        (self.vault / "프로젝트" / "Stratum Design.md").write_text(
            "---\ntitle: Stratum Design\ncategory: 프로젝트\ntags: [stratum, rag]\n---\n\n"
            "> [!ABSTRACT] Stratum\n> 아키텍처 핵심 설계 문서입니다.\n",
            encoding="utf-8",
        )
        (self.vault / "내신" / "Math Midterm.md").write_text(
            "---\ntitle: Math Midterm\ncategory: 내신\ntags: [math]\n---\n\n"
            "> [!ABSTRACT] 수학\n> 이차방정식과 판별식 핵심 정리입니다.\n",
            encoding="utf-8",
        )

        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "STRATUM_VAULT",
                "STRATUM_APP_DATA_DIR",
                "STRATUM_CHAT_DIR",
                "STRATUM_CHAT_CONFIG_FILE",
                "STRATUM_PLUGIN_STATE_FILE",
                "STRATUM_USE_RAG",
                "STRATUM_TOKEN",
                "STRATUM_CHAT_CLI_CMD",
            )
        }
        os.environ["STRATUM_VAULT"] = str(self.vault)
        os.environ["STRATUM_APP_DATA_DIR"] = str(self.app_data)
        os.environ["STRATUM_CHAT_DIR"] = str(self.app_data / "chat")
        os.environ["STRATUM_CHAT_CONFIG_FILE"] = str(self.app_data / "chat-config.json")
        os.environ["STRATUM_PLUGIN_STATE_FILE"] = str(self.app_data / "plugin-state.json")
        os.environ["STRATUM_USE_RAG"] = "0"
        os.environ["STRATUM_TOKEN"] = ""
        os.environ["STRATUM_CHAT_CLI_CMD"] = ""

        from server import config, main as srv_main
        config.VAULT_ROOT = self.vault.resolve()
        config.APP_DATA_DIR = self.app_data.resolve()
        config.CHAT_DIR = (self.app_data / "chat").resolve()
        config.CHAT_CONFIG_FILE = (self.app_data / "chat-config.json").resolve()
        config.PLUGIN_STATE_FILE = (self.app_data / "plugin-state.json").resolve()
        config.PLUGINS_DIR = (ROOT_DIR / "plugins").resolve()
        config.USER_PLUGINS_DIR = (self.app_data / "plugins").resolve()
        config.USE_REAL_RAG = False
        config.ALLOW_INSECURE_NO_AUTH = True
        config.AUTH_TOKEN = ""
        config.AGENT_TOKEN = ""

        srv_main.vault_service.invalidate_index()
        srv_main.graph_bridge.invalidate()
        self.client = TestClient(srv_main.app)

    def tearDown(self) -> None:
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp_vault.cleanup()
        self.tmp_app_data.cleanup()

    def test_chat_plugin_manifest_valid(self) -> None:
        res = self.client.get("/api/plugins")
        self.assertEqual(res.status_code, 200)
        plugins = {p["id"]: p for p in res.json()["plugins"]}
        self.assertIn("chat-gemini-cli", plugins)
        self.assertTrue(plugins["chat-gemini-cli"]["valid"])
        self.assertTrue(plugins["chat-gemini-cli"]["enabled"])

    def test_rag_context_adapter_explicit_and_open_tabs(self) -> None:
        from server import main as srv_main
        from server.chat_backend import ChatContextScope, RagContextAdapter

        adapter = RagContextAdapter(srv_main.rag_bridge)
        chunks, citations = adapter.retrieve_context(
            "전혀 관련 없는 질문",
            scope=ChatContextScope(
                folders=["프로젝트"],
                explicit_paths=["내신/Math Midterm.md"],
                open_tab_paths=["프로젝트/Stratum Design.md"],
                top_k=5,
            ),
        )
        self.assertGreaterEqual(len(chunks), 2)
        self.assertEqual(citations[0].path, "내신/Math Midterm.md")
        self.assertEqual(citations[0].section, "@멘션")
        self.assertEqual(citations[1].path, "프로젝트/Stratum Design.md")
        self.assertEqual(citations[1].section, "열린 탭")

    def test_chat_stream_rag_fallback_and_session_persistence(self) -> None:
        # Force auto-detected CLI unavailable via env in isolated test so we deterministically hit rag-fallback
        os.environ["STRATUM_ALLOW_CUSTOM_CLI"] = "1"
        os.environ["STRATUM_CHAT_CLI_CMD"] = "nonexistent_stratum_cli_xyz"
        try:
            cfg_res = self.client.post(
                "/api/chat/config",
                json={"cli_command": "nonexistent_stratum_cli_xyz", "extra_args": [], "model": ""},
            )
            self.assertEqual(cfg_res.status_code, 200)
            self.assertEqual(cfg_res.json()["mode"], "rag-fallback")

            with self.client.stream(
                "POST",
                "/api/chat/stream",
                json={
                    "prompt": "Stratum 설계 핵심이 뭐야?",
                    "scope": {"folders": ["프로젝트"], "top_k": 4},
                },
            ) as resp:
                self.assertEqual(resp.status_code, 200)
                body = resp.read().decode("utf-8")

            events = _parse_sse(body)
            names = [n for n, _ in events]
            self.assertIn("meta", names)
            self.assertIn("citation", names)
            self.assertIn("token", names)
            self.assertIn("done", names)

            meta = next(d for n, d in events if n == "meta")
            sid = meta["session_id"]
            self.assertEqual(meta["mode"], "rag-fallback")
            done = next(d for n, d in events if n == "done")
            self.assertIn("[1]", done["message"]["content"])

            # Session list, read, and delete
            sessions = self.client.get("/api/chat/sessions").json()["sessions"]
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0]["id"], sid)
            self.assertEqual(sessions[0]["message_count"], 2)

            msgs = self.client.get(f"/api/chat/sessions/{sid}").json()["messages"]
            self.assertEqual(len(msgs), 2)
            self.assertEqual(msgs[0]["role"], "user")
            self.assertEqual(msgs[1]["role"], "assistant")

            self.assertEqual(self.client.delete(f"/api/chat/sessions/{sid}").status_code, 200)
            self.assertEqual(len(self.client.get("/api/chat/sessions").json()["sessions"]), 0)
        finally:
            os.environ.pop("STRATUM_ALLOW_CUSTOM_CLI", None)
            os.environ["STRATUM_CHAT_CLI_CMD"] = ""

    def test_chat_stream_live_mock_cli_subprocess(self) -> None:
        mock_script = self.app_data / "mock_cli.py"
        mock_script.write_text(
            "import json, sys\n"
            "_ = sys.stdin.read()\n"
            "print(json.dumps({'type': 'message', 'role': 'assistant', 'delta': '모의 CLI 응답입니다 '}), flush=True)\n"
            "print(json.dumps({'type': 'message', 'role': 'assistant', 'delta': '[1]'}), flush=True)\n",
            encoding="utf-8",
        )
        os.environ["STRATUM_ALLOW_CUSTOM_CLI"] = "1"
        try:
            cfg_res = self.client.post(
                "/api/chat/config",
                json={"cli_command": sys.executable, "extra_args": [str(mock_script)], "model": ""},
            )
            self.assertEqual(cfg_res.status_code, 200)
            self.assertEqual(cfg_res.json()["mode"], "cli")

            with self.client.stream(
                "POST",
                "/api/chat/stream",
                json={
                    "prompt": "Stratum",
                    "scope": {"explicit_paths": ["프로젝트/Stratum Design.md"], "top_k": 3},
                },
            ) as resp:
                self.assertEqual(resp.status_code, 200)
                body = resp.read().decode("utf-8")

            events = _parse_sse(body)
            meta = next(d for n, d in events if n == "meta")
            self.assertEqual(meta["mode"], "cli")
            done = next(d for n, d in events if n == "done")
            self.assertEqual(done["message"]["content"], "모의 CLI 응답입니다 [1]")
            self.assertEqual(done["message"]["citations"][0]["path"], "프로젝트/Stratum Design.md")
        finally:
            os.environ.pop("STRATUM_ALLOW_CUSTOM_CLI", None)


if __name__ == "__main__":
    unittest.main()
