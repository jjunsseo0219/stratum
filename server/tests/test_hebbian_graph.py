"""Comprehensive tests for Hebbian Weighted Knowledge Graph (Schema v3)."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from server import config
from server.hebbian_graph import canonical_edge_key, compute_synapse_weight
from server.rag_bridge import RagBridge
from server.search_index import SCHEMA_VERSION, SearchIndex
from server.semantic_local import compute_graph_ppr
from server.vault_service import VaultService


class TestHebbianGraph(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_vault = tempfile.TemporaryDirectory(prefix="stratum_hebb_vault_")
        self._tmp_app = tempfile.TemporaryDirectory(prefix="stratum_hebb_app_")
        self.vault_dir = Path(self._tmp_vault.name)
        self.app_data = Path(self._tmp_app.name)

        (self.vault_dir / "기술").mkdir(parents=True)
        (self.vault_dir / "학습").mkdir(parents=True)

        self._orig_cfg = {
            k: getattr(config, k)
            for k in (
                "VAULT_ROOT",
                "APP_DATA_DIR",
                "SEARCH_INDEX_FILE",
                "SEARCH_CONFIG_FILE",
                "USE_REAL_RAG",
                "ALLOW_INSECURE_NO_AUTH",
                "AUTH_TOKEN",
                "AGENT_TOKEN",
            )
        }
        self.ui_tok = "ui-hebbian-test-token-123456"
        self.agent_tok = "agent-hebbian-test-token-123456"
        config.VAULT_ROOT = self.vault_dir.resolve()
        config.APP_DATA_DIR = self.app_data.resolve()
        config.SEARCH_INDEX_FILE = (self.app_data / "cache" / "vault_index.sqlite").resolve()
        config.SEARCH_CONFIG_FILE = (self.app_data / "search-config.json").resolve()
        config.USE_REAL_RAG = False
        config.ALLOW_INSECURE_NO_AUTH = False
        config.AUTH_TOKEN = self.ui_tok
        config.AGENT_TOKEN = self.agent_tok

        self.vault = VaultService()
        self.index = SearchIndex(self.vault)
        self.bridge = RagBridge(self.vault)

    def tearDown(self) -> None:
        for k, v in self._orig_cfg.items():
            setattr(config, k, v)
        self._tmp_vault.cleanup()
        self._tmp_app.cleanup()

    def _write(self, rel: str, content: str) -> Path:
        fp = self.vault_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
        return fp

    def test_structural_density_position_and_bidirectional_bonus(self) -> None:
        filler = "\n".join(f"본문 줄 {i} 내용입니다." for i in range(1, 22))
        self._write(
            "기술/Seed.md",
            "---\ntitle: 시드\ntags: [core]\n---\n\n"
            "상단 핵심 개념으로 [[Strong]]을 먼저 다룬다.\n"
            "추가적으로 [[Strong]]의 원리를 재확인한다.\n"
            f"{filler}\n"
            "## 연결 노트\n"
            "- [[Weak]]\n",
        )
        self._write(
            "기술/Strong.md",
            "---\ntitle: 강한 연결\ntags: [core]\n---\n\n"
            "핵심 전제로 [[Seed]]와 상호 연결된다.\n",
        )
        self._write(
            "학습/Weak.md",
            "---\ntitle: 약한 연결\ntags: [misc]\n---\n\n"
            "단순 참고용 메모.\n",
        )
        self.vault.invalidate_index()
        self.index.sync_vault(include_past=False)
        wmap = self.index.hebbian.get_edge_weights_map(explicit_only=True)

        k_strong = canonical_edge_key("기술/Seed.md", "기술/Strong.md")
        k_weak = canonical_edge_key("기술/Seed.md", "학습/Weak.md")
        self.assertIn(k_strong, wmap)
        self.assertIn(k_weak, wmap)
        self.assertGreater(wmap[k_strong]["structural_density"], wmap[k_weak]["structural_density"])
        self.assertGreater(wmap[k_strong]["weight"], wmap[k_weak]["weight"])

    def test_schema_v2_to_v3_non_destructive_migration(self) -> None:
        db_path = config.SEARCH_INDEX_FILE
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                "CREATE TABLE notes (rel_path TEXT PRIMARY KEY, mtime_ns INTEGER, size INTEGER, title TEXT, "
                "category TEXT, tags_json TEXT, summary TEXT, body TEXT, is_past INTEGER, date TEXT)"
            )
            conn.execute(
                "CREATE TABLE note_vectors (rel_path TEXT PRIMARY KEY, provider TEXT, model TEXT, "
                "mtime_ns INTEGER, dims INTEGER, vector_json TEXT)"
            )
            conn.execute(
                "CREATE TABLE note_sections (section_id TEXT PRIMARY KEY, rel_path TEXT, section_idx INTEGER, "
                "heading TEXT, start_line INTEGER, text TEXT, mtime_ns INTEGER)"
            )
            conn.execute(
                "CREATE TABLE term_aliases (term_norm TEXT, alias_norm TEXT, alias_display TEXT, rel_path TEXT, source TEXT, PRIMARY KEY (term_norm, alias_norm, rel_path))"
            )
            conn.execute(
                "CREATE TABLE section_lsa (section_id TEXT PRIMARY KEY, rel_path TEXT, dims INTEGER, vec_blob BLOB, mtime_ns INTEGER)"
            )
            conn.execute("CREATE TABLE lsa_model_meta (key TEXT PRIMARY KEY, value_blob BLOB)")
            conn.execute(
                "CREATE VIRTUAL TABLE notes_fts USING fts5(rel_path UNINDEXED, title, headings, tags, summary, body, tokenize='unicode61')"
            )
            conn.execute(
                "CREATE VIRTUAL TABLE notes_fts_trigram USING fts5(rel_path UNINDEXED, title, headings, tags, body, tokenize='trigram')"
            )
            conn.execute(
                "INSERT INTO notes VALUES ('기술/KeepV2.md', 100, 50, '보존', '기술', '[]', '요약', '본문', 0, '2026-12-01')"
            )
            conn.execute(
                "INSERT INTO note_vectors VALUES ('기술/KeepV2.md', 'ollama', 'bge-m3', 100, 2, ?)",
                (json.dumps([0.6, 0.8]),),
            )
            conn.execute("PRAGMA user_version = 2")
            conn.commit()
        finally:
            conn.close()

        idx = SearchIndex(self.vault)
        c2 = idx._connect()
        try:
            ver = int(c2.execute("PRAGMA user_version").fetchone()[0])
            self.assertEqual(ver, SCHEMA_VERSION)
            self.assertEqual(int(c2.execute("SELECT COUNT(*) FROM notes WHERE rel_path='기술/KeepV2.md'").fetchone()[0]), 1)
            self.assertEqual(int(c2.execute("SELECT COUNT(*) FROM note_vectors WHERE rel_path='기술/KeepV2.md'").fetchone()[0]), 1)
            tables = {str(r[0]) for r in c2.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertIn("edge_weights", tables)
        finally:
            c2.close()

    def test_hebbian_co_access_window_cooldown_and_decay(self) -> None:
        self._write("기술/A.md", "---\ntitle: A\ntags: [t]\n---\n\n링크 [[B]]\n")
        self._write("기술/B.md", "---\ntitle: B\ntags: [t]\n---\n\n본문 B\n")
        self._write("학습/Latent.md", "---\ntitle: Latent\ntags: [u]\n---\n\n미연결 노트\n")
        self.vault.invalidate_index()
        self.index.sync_vault(include_past=False)

        t0 = 1_700_000_000.0
        hebb = self.index.hebbian
        hebb.record_note_access("기술/A.md", now_ts=t0)
        boosted = hebb.record_note_access("기술/B.md", now_ts=t0 + 20.0)
        self.assertEqual(len(boosted), 1)
        co1 = boosted[0]["co_access_count"]
        w1 = boosted[0]["weight"]

        # Within 10s cooldown -> ignored
        boosted_cd = hebb.record_note_access("기술/A.md", now_ts=t0 + 25.0)
        self.assertEqual(boosted_cd, [])

        # Latent unlinked pair boosted twice -> appears in suggest_wikilinks
        hebb.record_note_access("학습/Latent.md", now_ts=t0 + 60.0)
        hebb.record_note_access("기술/A.md", now_ts=t0 + 80.0)
        hebb.record_note_access("학습/Latent.md", now_ts=t0 + 100.0)
        latent = hebb.get_latent_co_accessed("기술/A.md", min_co_access=1.5, now_ts=t0 + 105.0)
        self.assertTrue(any(it["path"] == "학습/Latent.md" for it in latent))

        # 60-day decay (~2 half-lives -> ~25% remaining)
        w_after_decay = compute_synapse_weight(0.0, 0.0, co1, t0 + 20.0, t0 + 20.0 + 60 * 86400.0)
        self.assertLess(w_after_decay, w1)

        # Very long elapsed time (365 days) -> apply_decay_sweep prunes latent row while preserving explicit
        sweep = hebb.apply_decay_sweep(now_ts=t0 + 365 * 86400.0, prune_threshold=0.05)
        self.assertGreaterEqual(sweep["pruned"], 1)
        wmap_exp = hebb.get_edge_weights_map(explicit_only=True, now_ts=t0 + 365 * 86400.0)
        self.assertIn(canonical_edge_key("기술/A.md", "기술/B.md"), wmap_exp)

    def test_weighted_ppr_prefers_strong_synapse_over_weak(self) -> None:
        self._write("기술/Root.md", "---\ntitle: Root\ntags: [g]\n---\n\n[[StrongNb]] 그리고 [[WeakNb]]\n")
        self._write("기술/StrongNb.md", "---\ntitle: StrongNb\ntags: [g]\n---\n\n강한 연결\n")
        self._write("기술/WeakNb.md", "---\ntitle: WeakNb\ntags: [g]\n---\n\n약한 연결\n")
        self.vault.invalidate_index()
        self.vault.ensure_link_index(force=True)

        ew = {
            canonical_edge_key("기술/Root.md", "기술/StrongNb.md"): 0.96,
            canonical_edge_key("기술/Root.md", "기술/WeakNb.md"): 0.16,
        }
        ranked, _ = compute_graph_ppr(
            {"기술/Root.md": 1.0},
            self.vault.get_outbound_map(),
            self.vault.get_inbound_map(),
            self.vault.get_note_meta_map(),
            edge_weights=ew,
        )
        paths = [p for p, _ in ranked if p != "기술/Root.md"]
        self.assertEqual(paths[0], "기술/StrongNb.md")
        scores = dict(ranked)
        self.assertGreater(scores["기술/StrongNb.md"], scores["기술/WeakNb.md"])

    def test_graph_3d_local_preview_and_synapses_api(self) -> None:
        from server import main as srv_main

        self._write("기술/One.md", "---\ntitle: One\ntags: [api]\n---\n\n핵심 [[Two]]\n")
        self._write("기술/Two.md", "---\ntitle: Two\ntags: [api]\n---\n\n역참조 [[One]]\n")
        srv_main.vault_service.invalidate_index()
        srv_main.graph_bridge.invalidate()
        srv_main.rag_bridge.search_index.sync_vault(include_past=False)

        client = TestClient(srv_main.app)
        ui_h = {"X-Stratum-Token": self.ui_tok}
        agent_h = {"X-Stratum-Token": self.agent_tok}

        # Preview read does NOT trigger Hebbian co-access boost
        srv_main.rag_bridge.search_index.hebbian._recent_accesses.clear()
        client.get("/api/notes/read", params={"path": "기술/One.md", "preview": "1"}, headers=ui_h)
        client.get("/api/notes/read", params={"path": "기술/Two.md", "preview": "1"}, headers=ui_h)
        syn_prev = client.get("/api/graph/synapses", headers=ui_h).json()["synapses"]
        self.assertEqual(syn_prev[0]["co_access_count"], 0.0)

        # Real reads boost co_access_count
        client.get("/api/notes/read", params={"path": "기술/One.md"}, headers=ui_h)
        client.get("/api/notes/read", params={"path": "기술/Two.md"}, headers=ui_h)
        syn_after = client.get("/api/graph/synapses", headers=ui_h).json()["synapses"]
        self.assertGreaterEqual(syn_after[0]["co_access_count"], 1.0)

        # /api/graph/3d & /api/graph/local expose weight
        g3d = client.get("/api/graph/3d", headers=ui_h).json()
        self.assertGreater(g3d["doc_links"][0]["weight"], 0.15)
        gloc = client.get("/api/graph/local", params={"path": "기술/One.md"}, headers=ui_h).json()
        self.assertGreater(gloc["edges"][0]["weight"], 0.15)

        # Agent token can read synapses, cannot trigger decay
        self.assertEqual(client.get("/api/graph/synapses", headers=agent_h).status_code, 200)
        self.assertEqual(client.post("/api/graph/synapses/decay", headers=agent_h).status_code, 403)
        r_dec = client.post("/api/graph/synapses/decay", headers=ui_h)
        self.assertEqual(r_dec.status_code, 200)
        self.assertTrue(r_dec.json()["ok"])


if __name__ == "__main__":
    unittest.main()
