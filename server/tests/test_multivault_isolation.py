"""Tests for multi-vault state isolation and one-time legacy migration."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from mcp_server import stratum_bridge
from server import config
from server.proposals import ProposalStore
from server.search_index import SearchIndex
from server.vault_service import VaultService


class TestMultiVaultIsolation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_root = tempfile.TemporaryDirectory(prefix="stratum_mv_")
        self.root = Path(self._tmp_root.name)
        self.app_data = self.root / "app_data"
        self.vault_a = self.root / "vault_a"
        self.vault_b = self.root / "vault_b"
        self.vault_a.mkdir(parents=True)
        self.vault_b.mkdir(parents=True)
        self.app_data.mkdir(parents=True)

        self._env_keys = (
            "STRATUM_VAULT",
            "STRATUM_APP_DATA_DIR",
            "STRATUM_RECOVERY_DIR",
            "STRATUM_PROPOSALS_DIR",
            "STRATUM_PROPOSALS_BACKUP_DIR",
            "STRATUM_INBOX_DIR",
            "STRATUM_INBOX_INDEX_FILE",
            "STRATUM_CHAT_DIR",
            "STRATUM_HANDOFF_DIR",
            "STRATUM_AUTOMATION_CONFIG_FILE",
            "STRATUM_AUTOMATION_LOG_FILE",
            "STRATUM_SEARCH_INDEX_FILE",
            "STRATUM_SEARCH_CONFIG_FILE",
            "STRATUM_PLUGIN_STATE_FILE",
            "STRATUM_CHAT_CONFIG_FILE",
            "STRATUM_USER_PLUGINS_DIR",
        )
        self._orig_env = {k: os.environ.get(k) for k in self._env_keys}
        for k in self._env_keys:
            os.environ.pop(k, None)
        self._orig_cfg = {
            k: getattr(config, k)
            for k in (
                "VAULT_ROOT",
                "APP_DATA_DIR",
                "VAULT_DATA_DIR",
                "RECOVERY_DIR",
                "PROPOSALS_DIR",
                "PROPOSALS_BACKUP_DIR",
                "PLUGIN_STATE_FILE",
                "USER_PLUGINS_DIR",
                "INBOX_DIR",
                "INBOX_INDEX_FILE",
                "CHAT_DIR",
                "CHAT_CONFIG_FILE",
                "HANDOFF_DIR",
                "AUTOMATION_CONFIG_FILE",
                "AUTOMATION_LOG_FILE",
                "SEARCH_INDEX_FILE",
                "SEARCH_CONFIG_FILE",
            )
        }

    def tearDown(self) -> None:
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        for k, v in self._orig_cfg.items():
            setattr(config, k, v)
        self._tmp_root.cleanup()

    def test_vault_id_normalization_and_uniqueness(self) -> None:
        id_a = config.get_vault_id(self.vault_a)
        id_b = config.get_vault_id(self.vault_b)
        self.assertEqual(len(id_a), 12)
        self.assertNotEqual(id_a, id_b)
        self.assertEqual(id_a, stratum_bridge.get_vault_id(self.vault_a))
        self.assertEqual(id_b, stratum_bridge.get_vault_id(self.vault_b))

        if config._is_windows():
            self.assertEqual(
                config.get_vault_id(str(self.vault_a).upper()),
                config.get_vault_id(str(self.vault_a).lower()),
            )

    def test_two_vaults_isolate_index_proposals_chat_and_recovery(self) -> None:
        (self.vault_a / "notes").mkdir()
        (self.vault_a / "notes" / "alpha.md").write_text("# Alpha\nalphaonlyxyz\n", encoding="utf-8")
        (self.vault_b / "notes").mkdir()
        (self.vault_b / "notes" / "beta.md").write_text("# Beta\nbetaonlyqwe\n", encoding="utf-8")

        # Configure Vault A
        vdir_a = config.configure_vault_paths(self.vault_a, self.app_data)
        vs_a = VaultService()
        idx_a = SearchIndex(vs_a)
        idx_a.sync_vault(include_past=False)
        ps_a = ProposalStore(vs_a)
        prop_a = ps_a.create_proposal("notes/alpha.md", "# Alpha Updated\n", reason="vault A")
        vs_a.record_recovery_snapshot("notes/alpha.md", "# Alpha Original\n", force=True)
        config.CHAT_DIR.mkdir(parents=True, exist_ok=True)
        (config.CHAT_DIR / "chat_a.jsonl").write_text('{"role":"user","content":"hi A"}\n', encoding="utf-8")

        self.assertTrue(config.SEARCH_INDEX_FILE.is_file())
        self.assertEqual(len(ps_a.list_proposals(status="pending")), 1)
        self.assertEqual(config.CHAT_DIR.parent, vdir_a)

        # Switch to Vault B
        vdir_b = config.configure_vault_paths(self.vault_b, self.app_data)
        self.assertNotEqual(vdir_a, vdir_b)
        vs_b = VaultService()
        idx_b = SearchIndex(vs_b)
        idx_b.sync_vault(include_past=False)
        ps_b = ProposalStore(vs_b)

        # Vault B must see zero Vault A proposals, chat logs, recovery snapshots, or search hits
        self.assertEqual(ps_b.list_proposals(status="all"), [])
        self.assertFalse((config.CHAT_DIR / "chat_a.jsonl").exists())
        self.assertEqual(vs_b.list_recovery_snapshots("notes/alpha.md"), [])
        res_b = idx_b.search("alphaonlyxyz", mode="text")
        self.assertEqual(res_b["results"], [])
        res_b_own = idx_b.search("betaonlyqwe", mode="text")
        self.assertEqual(res_b_own["results"][0]["path"], "notes/beta.md")

        # Global config files remain shared across vaults
        self.assertEqual(config.PLUGIN_STATE_FILE, (self.app_data / "plugin-state.json").resolve())
        self.assertEqual(config.CHAT_CONFIG_FILE, (self.app_data / "chat-config.json").resolve())

        # Switching back to Vault A preserves all Vault A data
        config.configure_vault_paths(self.vault_a, self.app_data)
        ps_a2 = ProposalStore(VaultService())
        self.assertEqual(ps_a2.list_proposals(status="pending")[0]["id"], prop_a["id"])
        self.assertTrue((config.CHAT_DIR / "chat_a.jsonl").is_file())

    def test_legacy_global_state_migrates_once_to_first_vault_only(self) -> None:
        (self.app_data / "proposals").mkdir(parents=True)
        (self.app_data / "proposals" / "prop_legacy.json").write_text('{"id":"prop_legacy"}', encoding="utf-8")
        (self.app_data / "chat").mkdir(parents=True)
        (self.app_data / "chat" / "old.jsonl").write_text('{"role":"user","content":"legacy"}\n', encoding="utf-8")
        (self.app_data / "cache").mkdir(parents=True)
        legacy_db = self.app_data / "cache" / "vault_index.sqlite"
        with closing(sqlite3.connect(str(legacy_db))) as conn:
            conn.execute("CREATE TABLE t (k TEXT)")
            conn.execute("INSERT INTO t VALUES ('legacy')")
            conn.commit()
        (self.app_data / "inbox-index.json").write_text(json.dumps({"items": [{"id": "old"}]}), encoding="utf-8")

        migrated_a = config.migrate_legacy_global_state_if_needed(self.vault_a, self.app_data)
        self.assertTrue(migrated_a)
        vdir_a = config.get_vault_data_dir(self.vault_a, self.app_data)
        self.assertTrue((vdir_a / "proposals" / "prop_legacy.json").is_file())
        self.assertTrue((vdir_a / "chat" / "old.jsonl").is_file())
        self.assertTrue((vdir_a / "cache" / "vault_index.sqlite").is_file())
        self.assertTrue((vdir_a / "inbox-index.json").is_file())
        self.assertTrue((vdir_a / ".migrated").is_file())
        self.assertTrue((self.app_data / ".legacy-migrated").is_file())

        # Second vault MUST NOT inherit the migrated legacy data
        migrated_b = config.migrate_legacy_global_state_if_needed(self.vault_b, self.app_data)
        self.assertFalse(migrated_b)
        vdir_b = config.get_vault_data_dir(self.vault_b, self.app_data)
        self.assertFalse((vdir_b / "proposals" / "prop_legacy.json").exists())

    def test_explicit_env_overrides_win_over_vault_isolation(self) -> None:
        custom_props = self.root / "custom_props"
        custom_db = self.root / "custom_index.sqlite"
        with mock.patch.dict(
            os.environ,
            {
                "STRATUM_PROPOSALS_DIR": str(custom_props),
                "STRATUM_SEARCH_INDEX_FILE": str(custom_db),
            },
            clear=False,
        ):
            config.configure_vault_paths(self.vault_a, self.app_data)
            self.assertEqual(config.PROPOSALS_DIR, custom_props.resolve())
            self.assertEqual(config.SEARCH_INDEX_FILE, custom_db.resolve())
            self.assertEqual(stratum_bridge.get_proposals_dir(), custom_props.resolve())


if __name__ == "__main__":
    unittest.main()
