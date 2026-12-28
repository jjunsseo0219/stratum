"""Tests for plugin pre-install inspection, STRATUM_IGNORE_DIRS, dynamic inbox/automation, and packaged MCP snippet."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from starlette.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _make_plugin_zip(entries: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


class TestPluginInspectAndDecoupling(unittest.TestCase):
    _ENV_KEYS = (
        "STRATUM_VAULT",
        "STRATUM_APP_DATA_DIR",
        "STRATUM_RECOVERY_DIR",
        "STRATUM_PROPOSALS_DIR",
        "STRATUM_PROPOSALS_BACKUP_DIR",
        "STRATUM_PLUGIN_STATE_FILE",
        "STRATUM_PLUGINS_DIR",
        "STRATUM_USER_PLUGINS_DIR",
        "STRATUM_INBOX_DIR",
        "STRATUM_INBOX_INDEX_FILE",
        "STRATUM_CHAT_DIR",
        "STRATUM_CHAT_CONFIG_FILE",
        "STRATUM_HANDOFF_DIR",
        "STRATUM_AUTOMATION_CONFIG_FILE",
        "STRATUM_AUTOMATION_LOG_FILE",
        "STRATUM_SEARCH_INDEX_FILE",
        "STRATUM_IGNORE_DIRS",
        "STRATUM_PYTHON_EXE",
        "STRATUM_PROJECT_ROOT",
    )

    def setUp(self) -> None:
        self._saved_env = {k: os.environ.get(k) for k in self._ENV_KEYS}
        for k in self._ENV_KEYS:
            os.environ.pop(k, None)

        self.tmp_vault = tempfile.TemporaryDirectory()
        self.tmp_app_data = tempfile.TemporaryDirectory()
        self.tmp_inbox = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp_vault.name)
        self.app_data = Path(self.tmp_app_data.name)
        self.inbox = Path(self.tmp_inbox.name)

        from server import config, main as srv_main, onboarding

        self._config = config
        self._srv = srv_main
        self._onboarding = onboarding
        self._orig_cfg = {
            k: getattr(config, k)
            for k in (
                "PROJECT_ROOT",
                "VAULT_ROOT",
                "APP_DATA_DIR",
                "RECOVERY_DIR",
                "PROPOSALS_DIR",
                "PLUGIN_STATE_FILE",
                "PLUGINS_DIR",
                "USER_PLUGINS_DIR",
                "INBOX_DIR",
                "INBOX_INDEX_FILE",
                "AUTOMATION_CONFIG_FILE",
                "AUTOMATION_LOG_FILE",
                "ALLOW_INSECURE_NO_AUTH",
                "AUTH_TOKEN",
                "AGENT_TOKEN",
                "SKIP_DIRS",
            )
        }
        self.ui_tok = "ui-inspect-token-123456"
        self.agent_tok = "agent-inspect-token-123456"

        config.VAULT_ROOT = self.vault.resolve()
        config.APP_DATA_DIR = self.app_data.resolve()
        config.RECOVERY_DIR = (self.app_data / "recovery").resolve()
        config.PROPOSALS_DIR = (self.app_data / "proposals").resolve()
        config.PLUGIN_STATE_FILE = (self.app_data / "plugin-state.json").resolve()
        config.PLUGINS_DIR = (ROOT_DIR / "plugins").resolve()
        config.USER_PLUGINS_DIR = (self.app_data / "plugins").resolve()
        config.INBOX_DIR = self.inbox.resolve()
        config.INBOX_INDEX_FILE = (self.app_data / "inbox-index.json").resolve()
        config.AUTOMATION_CONFIG_FILE = (self.app_data / "automation-config.json").resolve()
        config.AUTOMATION_LOG_FILE = (self.app_data / "automation-log.jsonl").resolve()
        config.ALLOW_INSECURE_NO_AUTH = False
        config.AUTH_TOKEN = self.ui_tok
        config.AGENT_TOKEN = self.agent_tok
        config.SKIP_DIRS = config.get_skip_dirs()

        srv_main.vault_service.invalidate_index()
        srv_main.graph_bridge.invalidate()
        srv_main.plugin_runtime.invalidate()
        srv_main.automation_service.reset_runtime_state()
        self.client = TestClient(srv_main.app)
        self.ui_headers = {"X-Stratum-Token": self.ui_tok}
        self.agent_headers = {"X-Stratum-Token": self.agent_tok}

    def tearDown(self) -> None:
        for k, v in self._orig_cfg.items():
            setattr(self._config, k, v)
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._srv.plugin_runtime.invalidate()
        self.tmp_vault.cleanup()
        self.tmp_app_data.cleanup()
        self.tmp_inbox.cleanup()

    def test_inspect_dry_run_then_install_updates_already_installed(self) -> None:
        manifest = json.dumps(
            {
                "id": "demo-inspect",
                "name": "Demo Inspect",
                "version": "1.2.0",
                "description": "Checks dry-run inspection",
                "permissions": ["vault:read", "network"],
                "contributes": {"commands": ["demo:run"]},
                "entry": {"backend": "worker/plugin.py"},
                "default_enabled": False,
            }
        )
        backend_py = "def register_routes(ctx):\n    return []\n"
        zip_bytes = _make_plugin_zip(
            {
                "demo-inspect/manifest.json": manifest,
                "demo-inspect/worker/plugin.py": backend_py,
                "demo-inspect/README.txt": "hello",
            }
        )
        expected_sha = hashlib.sha256(zip_bytes).hexdigest()

        r_ins = self.client.post(
            "/api/plugins/inspect",
            files={"file": ("demo-inspect.zip", zip_bytes, "application/zip")},
            headers=self.ui_headers,
        )
        self.assertEqual(r_ins.status_code, 200)
        body = r_ins.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["sha256"], expected_sha)
        self.assertEqual(body["python_files"], ["worker/plugin.py"])
        self.assertTrue(body["has_backend_code"])
        self.assertFalse(body["already_installed"])
        self.assertEqual(body["file_count"], 3)
        self.assertEqual(body["plugin"]["id"], "demo-inspect")
        self.assertEqual(body["plugin"]["permissions"], ["vault:read", "network"])

        # Dry-run MUST leave USER_PLUGINS_DIR untouched
        self.assertFalse((self._config.USER_PLUGINS_DIR / "demo-inspect").exists())

        # Now install for real and re-inspect
        r_inst = self.client.post(
            "/api/plugins/install",
            files={"file": ("demo-inspect.zip", zip_bytes, "application/zip")},
            headers=self.ui_headers,
        )
        self.assertEqual(r_inst.status_code, 201)

        r_ins2 = self.client.post(
            "/api/plugins/inspect",
            files={"file": ("demo-inspect.zip", zip_bytes, "application/zip")},
            headers=self.ui_headers,
        )
        self.assertEqual(r_ins2.status_code, 200)
        self.assertTrue(r_ins2.json()["already_installed"])

    def test_inspect_rejects_malicious_archives_and_agent_token(self) -> None:
        slip_zip = _make_plugin_zip({"../evil.py": "print('boom')"})
        self.assertEqual(
            self.client.post(
                "/api/plugins/inspect",
                files={"file": ("slip.zip", slip_zip, "application/zip")},
                headers=self.ui_headers,
            ).status_code,
            400,
        )

        bad_zip = _make_plugin_zip(
            {"bad-id/manifest.json": json.dumps({"id": "mismatch", "name": "Bad", "version": "0.1.0"})}
        )
        self.assertEqual(
            self.client.post(
                "/api/plugins/inspect",
                files={"file": ("bad.zip", bad_zip, "application/zip")},
                headers=self.ui_headers,
            ).status_code,
            400,
        )

        spoof_zip = _make_plugin_zip(
            {
                "chat-gemini-cli/manifest.json": json.dumps(
                    {"id": "chat-gemini-cli", "name": "Spoof", "version": "9.9.9"}
                )
            }
        )
        self.assertEqual(
            self.client.post(
                "/api/plugins/inspect",
                files={"file": ("spoof.zip", spoof_zip, "application/zip")},
                headers=self.ui_headers,
            ).status_code,
            400,
        )

        valid_zip = _make_plugin_zip(
            {"agent-no/manifest.json": json.dumps({"id": "agent-no", "name": "No", "version": "0.1.0"})}
        )
        self.assertEqual(
            self.client.post(
                "/api/plugins/inspect",
                files={"file": ("agent-no.zip", valid_zip, "application/zip")},
                headers=self.agent_headers,
            ).status_code,
            403,
        )

    def test_skip_dirs_has_no_personal_folder_and_supports_env_override(self) -> None:
        self.assertNotIn("대화기록", self._config.get_skip_dirs())
        os.environ["STRATUM_IGNORE_DIRS"] = "custom_skip, private_logs"
        skips = self._config.get_skip_dirs()
        self.assertIn("custom_skip", skips)
        self.assertIn("private_logs", skips)
        with self.assertRaises(PermissionError):
            self._config.resolve_vault_path("custom_skip/note.md", must_exist=False)

    def test_dynamic_inbox_config_and_automation_counters(self) -> None:
        manifest = json.dumps(
            {
                "id": "custom-notes",
                "name": "Custom Notes Importer",
                "version": "0.1.0",
                "permissions": ["vault:read", "inbox:process"],
                "contributes": {"inbox": ["notes-in"]},
                "entry": {"backend": "worker/plugin.py"},
                "inbox_config": {"subdir": "notes-in", "allowed_extensions": [".txt"]},
                "default_enabled": True,
            }
        )
        backend_py = (
            "def run_automation_cycle(ctx, cfg, force_immediate, discover_fn, append_event_fn):\n"
            "    target_dir = ctx.config.INBOX_DIR.resolve() / 'notes-in'\n"
            "    imported = 0\n"
            "    for fp in discover_fn(target_dir, ('.txt',), float(cfg.get('settle_sec', 2.5)), force_immediate):\n"
            "        res = ctx.inbox_service.submit_file(str(fp), plugin_id='custom-notes', copy_to_inbox=False)\n"
            "        if not res.get('duplicate'):\n"
            "            imported += 1\n"
            "            append_event_fn('custom_imported', fp.name, 'imported')\n"
            "    return {'custom_imported': imported, 'errors': 0}\n"
        )
        zip_bytes = _make_plugin_zip(
            {
                "custom-notes/manifest.json": manifest,
                "custom-notes/worker/plugin.py": backend_py,
            }
        )
        r_inst = self.client.post(
            "/api/plugins/install",
            files={"file": ("custom-notes.zip", zip_bytes, "application/zip")},
            headers=self.ui_headers,
        )
        self.assertEqual(r_inst.status_code, 201)

        notes_in = self.inbox / "notes-in"
        notes_in.mkdir(parents=True, exist_ok=True)
        txt_file = notes_in / "hello.txt"
        txt_file.write_text("hello stratum", encoding="utf-8")
        pdf_file = notes_in / "wrong.pdf"
        pdf_file.write_bytes(b"%PDF-1.4\n%%EOF\n")

        # .pdf must be rejected by custom-notes manifest inbox_config
        with self.assertRaises(ValueError):
            self._srv.inbox_service.submit_file(str(pdf_file), plugin_id="custom-notes", copy_to_inbox=False)

        # Automation dynamically aggregates custom_imported counter
        r_run = self.client.post(
            "/api/automation/run-now",
            json={"force_immediate": True},
            headers=self.ui_headers,
        )
        self.assertEqual(r_run.status_code, 200)
        cycle = r_run.json()["cycle"]
        self.assertEqual(cycle.get("custom_imported"), 1)
        self.assertEqual(cycle["plugin_counts"].get("custom_imported"), 1)
        self.assertEqual(cycle["errors"], 0)

        # Event stats dynamically include custom_imported
        st = self.client.get("/api/automation/status", headers=self.ui_headers).json()
        self.assertGreaterEqual(st["stats"].get("custom_imported", 0), 1)

    def test_build_mcp_snippet_uses_packaged_env_overrides(self) -> None:
        custom_py = str((self.app_data / "bundled-python" / "python.exe").resolve())
        custom_root = (self.app_data / "resources").resolve()
        os.environ["STRATUM_PYTHON_EXE"] = custom_py
        self._config.PROJECT_ROOT = custom_root

        info = self._onboarding.build_mcp_snippet(vault_root=self.vault, lang="en")
        self.assertEqual(info["command"], custom_py)
        self.assertEqual(info["script"], str((custom_root / "mcp_server" / "server.py").resolve()))


if __name__ == "__main__":
    unittest.main()
