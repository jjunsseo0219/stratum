"""Isolated tests for built-in SQLite FTS5 search index & optional semantic embeddings."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


class TestSearchIndex(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_vault = tempfile.TemporaryDirectory()
        self.tmp_app = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp_vault.name)
        self.app_data = Path(self.tmp_app.name)

        (self.vault / "프로젝트").mkdir(parents=True)
        (self.vault / "내신").mkdir(parents=True)
        (self.vault / "past").mkdir(parents=True)
        (self.vault / "프로젝트" / "Quantum.md").write_text(
            "---\ntitle: 양자컴퓨팅 정리\ncategory: 프로젝트\ntags: [ai, physics]\n---\n\n"
            "큐비트와 중첩 원리에 대한 핵심 정리입니다. Entanglement overview.\n",
            encoding="utf-8",
        )
        (self.vault / "내신" / "Quadratic.md").write_text(
            "---\ntitle: 이차방정식\ncategory: 내신\ntags: [math]\n---\n\n"
            "판별식과 근의 공식 유도 과정.\n",
            encoding="utf-8",
        )
        (self.vault / "past" / "Archived.md").write_text(
            "---\ntitle: 보관 노트\ncategory: past\ntags: [old]\n---\n\n"
            "이 문서는 아카이브 전용 큐비트 노트입니다.\n",
            encoding="utf-8",
        )

        from server import config, main as srv_main
        self._config = config
        self._srv = srv_main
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
        self.ui_tok = "ui-search-test-token-123456"
        self.agent_tok = "agent-search-test-token-123456"

        config.VAULT_ROOT = self.vault.resolve()
        config.APP_DATA_DIR = self.app_data.resolve()
        config.SEARCH_INDEX_FILE = (self.app_data / "cache" / "vault_index.sqlite").resolve()
        config.SEARCH_CONFIG_FILE = (self.app_data / "search-config.json").resolve()
        config.USE_REAL_RAG = False
        config.ALLOW_INSECURE_NO_AUTH = False
        config.AUTH_TOKEN = self.ui_tok
        config.AGENT_TOKEN = self.agent_tok

        srv_main.vault_service.invalidate_index()
        self.client = TestClient(srv_main.app)
        self.ui_headers = {"X-Stratum-Token": self.ui_tok}
        self.agent_headers = {"X-Stratum-Token": self.agent_tok}

    def tearDown(self) -> None:
        for k, v in self._orig_cfg.items():
            setattr(self._config, k, v)
        self.tmp_vault.cleanup()
        self.tmp_app.cleanup()

    def test_fts5_korean_english_category_past_sync_and_rebuild(self) -> None:
        # Korean + English search via /api/search (Zero-Model hybrid RRF by default)
        r_ko = self.client.get("/api/search", params={"q": "큐비트", "mode": "hybrid"}, headers=self.ui_headers)
        self.assertEqual(r_ko.status_code, 200)
        body = r_ko.json()
        self.assertEqual(body["mode"], "hybrid")
        self.assertIn("FTS5", body["engine"])
        self.assertIn("RRF", body["engine"])
        self.assertEqual(body["results"][0]["path"], "프로젝트/Quantum.md")

        # Explicit lexical text mode
        r_txt = self.client.get("/api/search", params={"q": "큐비트", "mode": "text"}, headers=self.ui_headers)
        self.assertEqual(r_txt.status_code, 200)
        body_txt = r_txt.json()
        self.assertEqual(body_txt["mode"], "text")
        self.assertIn("FTS5", body_txt["engine"])
        self.assertEqual(body_txt["results"][0]["path"], "프로젝트/Quantum.md")

        # Korean partial substring supplement
        r_sub = self.client.get("/api/search", params={"q": "방정식"}, headers=self.ui_headers)
        self.assertEqual(r_sub.status_code, 200)
        self.assertEqual(r_sub.json()["results"][0]["path"], "내신/Quadratic.md")

        # Category filter
        r_cat = self.client.get("/api/search", params={"q": "큐비트", "category": "내신"}, headers=self.ui_headers)
        self.assertEqual(r_cat.json()["results"], [])

        # include_past toggle
        r_past = self.client.get("/api/search", params={"q": "큐비트", "include_past": "1"}, headers=self.ui_headers)
        paths_past = {it["path"] for it in r_past.json()["results"]}
        self.assertIn("past/Archived.md", paths_past)

        # Incremental single-note update & delete
        q_file = self.vault / "프로젝트" / "Quantum.md"
        q_file.write_text(q_file.read_text(encoding="utf-8") + "\n새로운 키워드 제타파동.\n", encoding="utf-8")
        self._srv.rag_bridge.schedule_incremental_sync("프로젝트/Quantum.md")
        r_new = self.client.get("/api/search", params={"q": "제타파동"}, headers=self.ui_headers)
        self.assertEqual(len(r_new.json()["results"]), 1)

        # Delete sqlite cache file -> automatically recreated and rebuilt on next search
        self._config.SEARCH_INDEX_FILE.unlink()
        self.assertFalse(self._config.SEARCH_INDEX_FILE.exists())
        r_re = self.client.get("/api/search", params={"q": "Entanglement"}, headers=self.ui_headers)
        self.assertTrue(self._config.SEARCH_INDEX_FILE.exists())
        self.assertEqual(r_re.json()["results"][0]["path"], "프로젝트/Quantum.md")

    def test_hybrid_rrf_semantic_provider_and_safe_fallback(self) -> None:
        # Configure openai-compatible provider with secret api_key
        r_cfg = self.client.post(
            "/api/search/config",
            json={
                "provider": "openai-compatible",
                "base_url": "https://example.invalid/v1",
                "model": "text-embedding-3-small",
                "api_key": "sk-secret-value-1234",
            },
            headers=self.ui_headers,
        )
        self.assertEqual(r_cfg.status_code, 200)
        cfg_body = r_cfg.json()
        self.assertTrue(cfg_body["has_api_key"])
        self.assertNotIn("api_key", cfg_body)
        self.assertNotIn("sk-secret-value-1234", json.dumps(cfg_body))

        # Agent token cannot update config or reindex, and does not see base_url
        self.assertEqual(
            self.client.post("/api/search/config", json={"provider": "fts5"}, headers=self.agent_headers).status_code,
            403,
        )
        self.assertEqual(
            self.client.post("/api/search/reindex", json={"embed": True}, headers=self.agent_headers).status_code,
            403,
        )
        r_agent_cfg = self.client.get("/api/search/config", headers=self.agent_headers).json()
        self.assertNotIn("base_url", r_agent_cfg)
        self.assertNotIn("api_key", r_agent_cfg)

        # Deterministic mock embedding vectors
        def _fake_embed(text: str, cfg: dict, timeout: float = 4.0) -> list[float]:
            if "양자" in text or "의미질의" in text:
                return [1.0, 0.0, 0.0]
            if "이차" in text:
                return [0.0, 1.0, 0.0]
            return [0.0, 0.0, 1.0]

        def _fake_embed_batch(texts: list[str], cfg: dict, timeout: float = 12.0) -> list[list[float]]:
            return [_fake_embed(t, cfg, timeout=timeout) for t in texts]

        with (
            patch("server.search_index._request_embedding", side_effect=_fake_embed),
            patch("server.search_index._request_embeddings_batch", side_effect=_fake_embed_batch),
        ):
            r_idx = self.client.post("/api/search/reindex", json={"embed": True}, headers=self.ui_headers)
            self.assertEqual(r_idx.status_code, 200)
            self.assertGreaterEqual(r_idx.json()["embedded"], 2)

            r_hyb = self.client.get("/api/search", params={"q": "의미질의", "mode": "hybrid"}, headers=self.ui_headers)
            self.assertEqual(r_hyb.status_code, 200)
            hyb = r_hyb.json()
            self.assertEqual(hyb["mode"], "hybrid")
            self.assertIn("RRF", hyb["engine"])
            self.assertEqual(hyb["results"][0]["path"], "프로젝트/Quantum.md")
            self.assertGreater(hyb["results"][0]["similarity"], 0.99)

            # Related notes uses cached vector similarity
            rel = self.client.get("/api/notes/related", params={"path": "프로젝트/Quantum.md"}, headers=self.ui_headers).json()
            self.assertEqual(rel["source"], "openai-compatible")

        # Provider outage falls back cleanly to FTS5 BM25
        with patch("server.search_index._request_embedding", side_effect=RuntimeError("connection refused")):
            r_fb = self.client.get("/api/search", params={"q": "큐비트", "mode": "hybrid"}, headers=self.ui_headers)
            self.assertEqual(r_fb.status_code, 200)
            fb = r_fb.json()
            self.assertEqual(fb["mode"], "text")
            self.assertIn("connection refused", fb.get("fallback_reason", ""))
            self.assertEqual(fb["results"][0]["path"], "프로젝트/Quantum.md")


if __name__ == "__main__":
    unittest.main()
