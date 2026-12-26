"""Unit tests verifying Stage 0–2 performance optimizations preserve correctness."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.routing import Route

from server import config
from server.graph_bridge import GraphBridge
from server.plugin_runtime import PluginContext, PluginRuntime
from server.proposals import ProposalStore
from server.search_index import SearchIndex
from server.vault_service import VaultService, VaultWatcher


class TestPerformanceOptimizations(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="stratum_perf_test_")
        self.root = Path(self._tmp.name)
        self.vault_dir = self.root / "vault"
        self.app_data = self.root / "appdata"
        self.proposals_dir = self.app_data / "proposals"
        (self.vault_dir / "프로젝트").mkdir(parents=True, exist_ok=True)
        (self.vault_dir / "past").mkdir(parents=True, exist_ok=True)
        self.proposals_dir.mkdir(parents=True, exist_ok=True)

        self._orig = {
            "VAULT_ROOT": config.VAULT_ROOT,
            "APP_DATA_DIR": config.APP_DATA_DIR,
            "PROPOSALS_DIR": config.PROPOSALS_DIR,
            "PROPOSALS_BACKUP_DIR": config.PROPOSALS_BACKUP_DIR,
            "SEARCH_INDEX_FILE": config.SEARCH_INDEX_FILE,
            "SEARCH_CONFIG_FILE": config.SEARCH_CONFIG_FILE,
            "RECOVERY_DIR": config.RECOVERY_DIR,
        }
        config.VAULT_ROOT = self.vault_dir.resolve()
        config.APP_DATA_DIR = self.app_data.resolve()
        config.PROPOSALS_DIR = self.proposals_dir.resolve()
        config.PROPOSALS_BACKUP_DIR = (self.root / "backup").resolve()
        config.SEARCH_INDEX_FILE = (self.app_data / "vault_index.sqlite").resolve()
        config.SEARCH_CONFIG_FILE = (self.app_data / "search_config.json").resolve()
        config.RECOVERY_DIR = (self.app_data / "recovery").resolve()

        (self.vault_dir / "프로젝트" / "Alpha.md").write_text(
            '---\ntitle: "Alpha"\ncategory: "프로젝트"\ntags: [perf]\n---\n\n> [!ABSTRACT] 요약\n> Alpha 요약\n\nLink to [[Beta]]\n',
            encoding="utf-8",
        )
        (self.vault_dir / "프로젝트" / "Beta.md").write_text(
            '---\ntitle: "Beta"\ncategory: "프로젝트"\ntags: [perf]\n---\n\n> [!ABSTRACT] 요약\n> Beta 요약\n\nBody text\n',
            encoding="utf-8",
        )
        (self.vault_dir / "past" / "Old.md").write_text("# Old\n", encoding="utf-8")
        (self.vault_dir / "프로젝트" / "token_secret.md").write_text("secret", encoding="utf-8")

        self.vault = VaultService()

    def tearDown(self) -> None:
        for k, v in self._orig.items():
            setattr(config, k, v)
        self._tmp.cleanup()

    def test_vault_watcher_scandir_and_internal_mtime_suppression(self) -> None:
        watcher = VaultWatcher(self.vault, interval=0.05)
        snap = watcher._scan_mtimes()
        self.assertIn("프로젝트/Alpha.md", snap)
        self.assertIn("프로젝트/Beta.md", snap)
        self.assertNotIn("past/Old.md", snap)
        self.assertNotIn("프로젝트/token_secret.md", snap)

        # Simulate internal save suppression in watcher loop
        async def _run() -> list[dict]:
            watcher._snapshot = watcher._scan_mtimes()
            q = watcher.subscribe()
            save_res = self.vault.save_note(
                "프로젝트/Alpha.md",
                '---\ntitle: "Alpha"\ncategory: "프로젝트"\ntags: [perf]\n---\n\n> [!ABSTRACT] 요약\n> Alpha 요약\n\nLink to [[Beta]]\nEdited prose\n',
                record_recovery=False,
            )
            watcher.mark_internal_mtime(save_res["path"], save_res["mtime_ns"])

            task = asyncio.create_task(watcher._loop())
            await asyncio.sleep(0.12)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            events = []
            while not q.empty():
                events.append(q.get_nowait())
            return events

        events = asyncio.run(_run())
        self.assertEqual(events, [])

    def test_incremental_link_index_update_on_save(self) -> None:
        self.vault.ensure_link_index(force=True)
        rev_before = self.vault.index_revision
        self.assertEqual(len(self.vault.get_inbound_map().get("프로젝트/Beta.md", [])), 1)

        # Plain prose edit -> incremental update, graph_dirty=False, no full rebuild
        with patch.object(self.vault, "invalidate_index", wraps=self.vault.invalidate_index) as inv_spy:
            res = self.vault.save_note(
                "프로젝트/Alpha.md",
                '---\ntitle: "Alpha"\ncategory: "프로젝트"\ntags: [perf]\n---\n\n> [!ABSTRACT] 요약\n> Alpha 요약\n\nLink to [[Beta]]\nMore prose\n',
                record_recovery=False,
            )
            self.assertFalse(res["graph_dirty"])
            self.assertEqual(inv_spy.call_count, 0)
            self.assertGreater(self.vault.index_revision, rev_before)

        # Remove wikilink -> inbound edge removed, graph_dirty=True
        res2 = self.vault.save_note(
            "프로젝트/Alpha.md",
            '---\ntitle: "Alpha"\ncategory: "프로젝트"\ntags: [perf]\n---\n\n> [!ABSTRACT] 요약\n> Alpha 요약\n\nNo links now\n',
            record_recovery=False,
        )
        self.assertTrue(res2["graph_dirty"])
        self.assertEqual(len(self.vault.get_inbound_map().get("프로젝트/Beta.md", [])), 0)

        # Title change -> triggers safe full invalidation
        with patch.object(self.vault, "invalidate_index", wraps=self.vault.invalidate_index) as inv_spy:
            res3 = self.vault.save_note(
                "프로젝트/Alpha.md",
                '---\ntitle: "Alpha Renamed"\ncategory: "프로젝트"\ntags: [perf]\n---\n\n> [!ABSTRACT] 요약\n> Alpha 요약\n',
                record_recovery=False,
            )
            self.assertTrue(res3["graph_dirty"])
            self.assertEqual(inv_spy.call_count, 1)

    def test_proposal_store_meta_cache_and_dir_invalidation(self) -> None:
        store = ProposalStore(self.vault)
        rec = store.create_proposal("프로젝트/Alpha.md", "new content", reason="test")
        self.assertEqual(len(store.list_proposals("pending")), 1)

        with patch.object(Path, "read_text", side_effect=AssertionError("should use meta cache")):
            items = store.list_proposals("pending", include_content=False)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["id"], rec["id"])

        # Accepting updates cache cleanly
        store.accept_proposal(rec["id"], force=True, decided_by="user")
        self.assertEqual(len(store.list_proposals("pending")), 0)
        self.assertEqual(len(store.list_proposals("accepted")), 1)

        # Directory switch invalidates cache
        other_dir = self.root / "other_proposals"
        other_dir.mkdir()
        config.PROPOSALS_DIR = other_dir.resolve()
        self.assertEqual(store.list_proposals("all"), [])

    def test_search_index_dirty_gating_and_batch_embeddings(self) -> None:
        idx = SearchIndex(self.vault)
        idx.search("Alpha", mode="text")
        with patch.object(idx, "sync_vault", wraps=idx.sync_vault) as sync_spy:
            res = idx.search("Alpha", mode="text")
            self.assertEqual(sync_spy.call_count, 0)
            self.assertGreater(len(res["results"]), 0)

        idx.mark_dirty()
        with patch.object(idx, "sync_vault", wraps=idx.sync_vault) as sync_spy:
            idx.search("Alpha", mode="text")
            self.assertEqual(sync_spy.call_count, 1)

        # Mock batched embedding API call
        cfg = {"provider": "ollama", "base_url": "http://127.0.0.1:11434", "model": "test-embed", "api_key": ""}
        idx.update_config(cfg)
        with patch("server.search_index._request_embeddings_batch", return_value=[[1.0, 0.0], [0.0, 1.0]]) as batch_mock:
            out = idx._embed_missing_notes(cfg, limit=None)
            self.assertEqual(batch_mock.call_count, 1)
            self.assertEqual(out["embedded"], 2)

        rel_sims = idx.get_related_by_vectors("프로젝트/Alpha.md", top_k=2)
        self.assertIsNotNone(rel_sims)

    def test_plugin_runtime_routes_cache_short_circuits_scan(self) -> None:
        async def _dummy(request):
            return None

        class _DummyLoader:
            def list_plugins(self):
                return []

        ctx = PluginContext(
            config=config,
            vault_service=self.vault,
            rag_bridge=None,
            graph_bridge=GraphBridge(self.vault),
            inbox_service=None,
            plugin_loader=_DummyLoader(),
            chat_service=None,
            vault_watcher=None,
            check_auth=lambda *a, **kw: None,
            json_body=lambda r: None,
            err=lambda e, c: None,
        )
        rt = PluginRuntime(ctx)
        rt._routes_cache = [Route("/api/dummy", _dummy)]
        with patch.object(rt, "_iter_loaded_plugins", side_effect=AssertionError("cache should bypass scan")):
            routes = rt.get_dynamic_routes()
            self.assertEqual(len(routes), 1)


if __name__ == "__main__":
    unittest.main()
