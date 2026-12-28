"""Tests for VaultWatcher native watchdog mode and polling fallback."""

from __future__ import annotations

import asyncio
import builtins
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from starlette.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from server import config  # noqa: E402
from server.vault_service import VaultService, VaultWatcher  # noqa: E402


async def _wait_for_event(q: asyncio.Queue[dict[str, object]], timeout: float = 4.0) -> dict[str, object]:
    raw = await asyncio.wait_for(q.get(), timeout=timeout)
    assert raw["event"] == "vault_changed"
    return json.loads(str(raw["data"]))


class TestNativeWatcher(unittest.TestCase):
    def setUp(self) -> None:
        self._saved_env = {k: v for k, v in os.environ.items() if k.startswith("STRATUM_")}
        for k in list(self._saved_env):
            os.environ.pop(k, None)

        self.tmp_vault = tempfile.TemporaryDirectory()
        self.tmp_data = tempfile.TemporaryDirectory()
        self.vault_path = Path(self.tmp_vault.name)
        self.app_data_path = Path(self.tmp_data.name)

        os.environ["STRATUM_DISABLE_DOTENV"] = "1"
        os.environ["STRATUM_ALLOW_NO_AUTH"] = "1"
        os.environ["STRATUM_TOKEN"] = ""
        os.environ["STRATUM_AGENT_TOKEN"] = ""
        os.environ["STRATUM_VAULT"] = str(self.vault_path)
        os.environ["STRATUM_APP_DATA_DIR"] = str(self.app_data_path)
        os.environ["STRATUM_IGNORE_DIRS"] = "private_logs"

        self._orig_cfg = {
            k: getattr(config, k)
            for k in (
                "VAULT_ROOT",
                "APP_DATA_DIR",
                "ALLOW_INSECURE_NO_AUTH",
                "AUTH_TOKEN",
                "AGENT_TOKEN",
                "SKIP_DIRS",
            )
        }
        config.VAULT_ROOT = self.vault_path.resolve()
        config.APP_DATA_DIR = self.app_data_path.resolve()
        config.ALLOW_INSECURE_NO_AUTH = True
        config.AUTH_TOKEN = ""
        config.AGENT_TOKEN = ""
        config.SKIP_DIRS = config.get_skip_dirs()

    def tearDown(self) -> None:
        for k, v in self._orig_cfg.items():
            setattr(config, k, v)
        for k in list(os.environ):
            if k.startswith("STRATUM_"):
                os.environ.pop(k, None)
        os.environ.update(self._saved_env)
        self.tmp_vault.cleanup()
        self.tmp_data.cleanup()

    def test_native_watcher_detects_create_modify_delete_and_filters(self) -> None:
        async def _scenario() -> None:
            vault = VaultService()
            changes = 0

            def _on_change() -> None:
                nonlocal changes
                changes += 1

            watcher = VaultWatcher(vault, interval=10.0, on_change=_on_change, debounce_sec=0.1)
            q = watcher.subscribe()
            await watcher.start()
            try:
                self.assertEqual(watcher.mode, "native")

                # Ignored paths should never emit events.
                (self.vault_path / ".git").mkdir(exist_ok=True)
                (self.vault_path / ".git" / "ignored.md").write_text("git", encoding="utf-8")
                (self.vault_path / "private_logs").mkdir(exist_ok=True)
                (self.vault_path / "private_logs" / "secret.md").write_text("ignore", encoding="utf-8")
                (self.vault_path / ".env").write_text("TOKEN=1", encoding="utf-8")
                (self.vault_path / "notes.tmp").write_text("temp", encoding="utf-8")

                # Valid note creation.
                note = self.vault_path / "Alpha.md"
                note.write_text("# Alpha\n", encoding="utf-8")
                ev_add = await _wait_for_event(q, timeout=4.0)
                self.assertIn("Alpha.md", ev_add["added"])
                self.assertNotIn("private_logs/secret.md", ev_add["added"])
                self.assertNotIn(".git/ignored.md", ev_add["added"])
                self.assertGreaterEqual(changes, 1)

                # Modify note externally.
                note.write_text("# Alpha\n\nUpdated body.\n", encoding="utf-8")
                ev_mod = await _wait_for_event(q, timeout=4.0)
                self.assertTrue("Alpha.md" in ev_mod["modified"] or "Alpha.md" in ev_mod["added"])

                # Delete note externally.
                note.unlink()
                ev_del = await _wait_for_event(q, timeout=4.0)
                self.assertIn("Alpha.md", ev_del["removed"])
            finally:
                watcher.unsubscribe(q)
                await watcher.stop()

        asyncio.run(_scenario())

    def test_native_watcher_suppresses_internal_mtime(self) -> None:
        async def _scenario() -> None:
            vault = VaultService()
            watcher = VaultWatcher(vault, interval=10.0, debounce_sec=0.1)
            q = watcher.subscribe()
            await watcher.start()
            try:
                self.assertEqual(watcher.mode, "native")
                note = self.vault_path / "Internal.md"
                note.write_text("# Internal Save\n", encoding="utf-8")
                mtime_ns = int(note.stat().st_mtime_ns)
                watcher.mark_internal_mtime("Internal.md", mtime_ns)
                with self.assertRaises(asyncio.TimeoutError):
                    await asyncio.wait_for(q.get(), timeout=0.6)
            finally:
                watcher.unsubscribe(q)
                await watcher.stop()

        asyncio.run(_scenario())

    def test_polling_mode_env_override_and_change_detection(self) -> None:
        os.environ["STRATUM_WATCHER_MODE"] = "polling"

        async def _scenario() -> None:
            vault = VaultService()
            watcher = VaultWatcher(vault, interval=0.12)
            q = watcher.subscribe()
            await watcher.start()
            try:
                self.assertEqual(watcher.mode, "polling")
                await asyncio.sleep(0.18)
                (self.vault_path / "Polled.md").write_text("# Polled\n", encoding="utf-8")
                ev = await _wait_for_event(q, timeout=3.0)
                self.assertIn("Polled.md", ev["added"])
            finally:
                watcher.unsubscribe(q)
                await watcher.stop()

        asyncio.run(_scenario())

    def test_fallback_to_polling_when_watchdog_import_fails(self) -> None:
        real_import = builtins.__import__

        def _fake_import(name: str, *args: object, **kwargs: object) -> object:
            if name == "watchdog" or name.startswith("watchdog."):
                raise ImportError("mocked missing watchdog")
            return real_import(name, *args, **kwargs)

        async def _scenario() -> None:
            vault = VaultService()
            watcher = VaultWatcher(vault, interval=5.0)
            with mock.patch("builtins.__import__", side_effect=_fake_import):
                await watcher.start()
                try:
                    self.assertEqual(watcher.mode, "polling")
                finally:
                    await watcher.stop()

        asyncio.run(_scenario())

    def test_fallback_to_polling_when_observer_start_fails(self) -> None:
        class _FailingObserver:
            def schedule(self, *_args: object, **_kwargs: object) -> None:
                return None

            def start(self) -> None:
                raise OSError("inotify watch limit reached")

            def stop(self) -> None:
                return None

            def join(self, timeout: float | None = None) -> None:
                return None

        async def _scenario() -> None:
            vault = VaultService()
            watcher = VaultWatcher(vault, interval=5.0)
            with mock.patch("watchdog.observers.Observer", _FailingObserver):
                await watcher.start()
                try:
                    self.assertEqual(watcher.mode, "polling")
                finally:
                    await watcher.stop()

        asyncio.run(_scenario())

    def test_status_endpoint_reports_watcher_mode(self) -> None:
        from server import main as srv_main

        client = TestClient(srv_main.app)
        resp = client.get("/api/status")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIn(body.get("watcher_mode"), ("native", "polling"))


if __name__ == "__main__":
    unittest.main()
