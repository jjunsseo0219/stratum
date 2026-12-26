"""Isolated tests for external user plugins (USER_PLUGINS_DIR, .zip install/uninstall, security)."""

from __future__ import annotations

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


def _make_plugin_zip(
    entries: dict[str, str | bytes],
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


class TestExternalPlugins(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_vault = tempfile.TemporaryDirectory()
        self.tmp_app_data = tempfile.TemporaryDirectory()
        self.tmp_inbox = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp_vault.name)
        self.app_data = Path(self.tmp_app_data.name)
        self.inbox = Path(self.tmp_inbox.name)

        from server import config, main as srv_main
        self._config = config
        self._srv = srv_main
        self._orig_cfg = {
            k: getattr(config, k)
            for k in (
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
            )
        }
        self.ui_tok = "ui-plugin-test-token-123456"
        self.agent_tok = "agent-plugin-test-token-123456"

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

        srv_main.vault_service.invalidate_index()
        srv_main.graph_bridge.invalidate()
        srv_main.automation_service.reset_runtime_state()
        self.client = TestClient(srv_main.app)
        self.ui_headers = {"X-Stratum-Token": self.ui_tok}
        self.agent_headers = {"X-Stratum-Token": self.agent_tok}

    def tearDown(self) -> None:
        for k, v in self._orig_cfg.items():
            setattr(self._config, k, v)
        self.tmp_vault.cleanup()
        self.tmp_app_data.cleanup()
        self.tmp_inbox.cleanup()

    def test_core_works_without_extracted_plugins(self) -> None:
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        st = self.client.get("/api/status", headers=self.ui_headers)
        self.assertEqual(st.status_code, 200)
        self.assertEqual(st.json()["review_exams"], 0)
        self.assertEqual(st.json()["review_handoffs"], 0)

        plugins_res = self.client.get("/api/plugins", headers=self.ui_headers)
        self.assertEqual(plugins_res.status_code, 200)
        ids = {p["id"] for p in plugins_res.json()["plugins"]}
        self.assertEqual(ids, {"chat-gemini-cli"})
        self.assertIn("user_plugins_dir", plugins_res.json())

        run_res = self.client.post(
            "/api/automation/run-now",
            json={"force_immediate": True},
            headers=self.ui_headers,
        )
        self.assertEqual(run_res.status_code, 200)
        self.assertEqual(run_res.json()["cycle"]["errors"], 0)

    def test_install_toggle_and_uninstall_user_plugin_zip(self) -> None:
        manifest = json.dumps(
            {
                "id": "demo-ext",
                "name": "Demo External",
                "version": "1.0.0",
                "description": "Test external plugin",
                "permissions": ["vault:read"],
                "contributes": {},
                "entry": {"backend": "worker/plugin.py"},
                "default_enabled": False,
            }
        )
        backend_py = (
            "from starlette.responses import JSONResponse\n"
            "from starlette.routing import Route\n"
            "def register_routes(ctx):\n"
            "    async def ping(request):\n"
            "        ctx.plugin_loader.require_permission('demo-ext', 'vault:read')\n"
            "        return JSONResponse({'ok': True, 'plugin': 'demo-ext'})\n"
            "    return [Route('/api/plugins/demo-ext/ping', ping, methods=['GET'])]\n"
        )
        zip_bytes = _make_plugin_zip(
            {
                "demo-ext/manifest.json": manifest,
                "demo-ext/worker/plugin.py": backend_py,
            }
        )
        r_inst = self.client.post(
            "/api/plugins/install",
            files={"file": ("demo-ext-1.0.0.zip", zip_bytes, "application/zip")},
            headers=self.ui_headers,
        )
        self.assertEqual(r_inst.status_code, 201)
        p = r_inst.json()["plugin"]
        self.assertEqual(p["id"], "demo-ext")
        self.assertEqual(p["source"], "user")
        self.assertTrue(p["removable"])
        self.assertFalse(p["enabled"])

        r_tog = self.client.post(
            "/api/plugins/demo-ext/toggle",
            json={"enabled": True},
            headers=self.ui_headers,
        )
        self.assertEqual(r_tog.status_code, 200)
        self.assertTrue(r_tog.json()["plugin"]["enabled"])

        # Dynamic HTTP route is immediately live without server restart
        r_ping = self.client.get("/api/plugins/demo-ext/ping", headers=self.ui_headers)
        self.assertEqual(r_ping.status_code, 200)
        self.assertEqual(r_ping.json(), {"ok": True, "plugin": "demo-ext"})

        r_del = self.client.delete("/api/plugins/demo-ext", headers=self.ui_headers)
        self.assertEqual(r_del.status_code, 200)
        ids_after = {x["id"] for x in self.client.get("/api/plugins", headers=self.ui_headers).json()["plugins"]}
        self.assertNotIn("demo-ext", ids_after)

        # Dynamic HTTP route disappears immediately after uninstall
        self.assertEqual(self.client.get("/api/plugins/demo-ext/ping", headers=self.ui_headers).status_code, 404)

        # State key should also be cleaned up
        if self._config.PLUGIN_STATE_FILE.is_file():
            state = json.loads(self._config.PLUGIN_STATE_FILE.read_text(encoding="utf-8"))
            self.assertNotIn("demo-ext", state.get("enabled", {}))

    def test_reject_zip_slip_invalid_manifest_and_bundled_overwrite_or_uninstall(self) -> None:
        slip_zip = _make_plugin_zip({"../evil.txt": "boom"})
        r_slip = self.client.post(
            "/api/plugins/install",
            files={"file": ("slip.zip", slip_zip, "application/zip")},
            headers=self.ui_headers,
        )
        self.assertEqual(r_slip.status_code, 400)

        bad_manifest_zip = _make_plugin_zip(
            {"bad-plugin/manifest.json": json.dumps({"id": "wrong-id", "name": "Bad", "version": "1.0.0"})}
        )
        r_bad = self.client.post(
            "/api/plugins/install",
            files={"file": ("bad.zip", bad_manifest_zip, "application/zip")},
            headers=self.ui_headers,
        )
        self.assertEqual(r_bad.status_code, 400)

        overwrite_zip = _make_plugin_zip(
            {
                "chat-gemini-cli/manifest.json": json.dumps(
                    {"id": "chat-gemini-cli", "name": "Spoof", "version": "9.9.9"}
                )
            }
        )
        r_ow = self.client.post(
            "/api/plugins/install",
            files={"file": ("spoof.zip", overwrite_zip, "application/zip")},
            headers=self.ui_headers,
        )
        self.assertEqual(r_ow.status_code, 400)

        r_del_bundled = self.client.delete("/api/plugins/chat-gemini-cli", headers=self.ui_headers)
        self.assertEqual(r_del_bundled.status_code, 400)

    def test_agent_token_restrictions_and_path_redaction(self) -> None:
        dummy_zip = _make_plugin_zip(
            {
                "agent-test/manifest.json": json.dumps(
                    {"id": "agent-test", "name": "A", "version": "0.1.0"}
                )
            }
        )
        self.assertEqual(
            self.client.post(
                "/api/plugins/install",
                files={"file": ("a.zip", dummy_zip, "application/zip")},
                headers=self.agent_headers,
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete("/api/plugins/chat-gemini-cli", headers=self.agent_headers).status_code,
            403,
        )
        res = self.client.get("/api/plugins", headers=self.agent_headers)
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertNotIn("plugins_dir", body)
        self.assertNotIn("user_plugins_dir", body)
        for p in body["plugins"]:
            self.assertNotIn("manifest_path", p)
            self.assertNotIn("plugin_dir", p)


if __name__ == "__main__":
    unittest.main()
