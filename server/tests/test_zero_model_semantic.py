"""Comprehensive unit tests for Stratum's Zero-Model 4-Signal Semantic Search Engine."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from server import config, semantic_local
from server.rag_bridge import RagBridge
from server.search_index import SCHEMA_VERSION, SearchIndex
from server.vault_service import VaultService


class TestZeroModelSemanticSearch(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_vault = tempfile.TemporaryDirectory(prefix="stratum_zm_vault_")
        self._tmp_app = tempfile.TemporaryDirectory(prefix="stratum_zm_app_")
        self.vault_dir = Path(self._tmp_vault.name)
        self.app_data = Path(self._tmp_app.name)

        (self.vault_dir / "기술").mkdir(parents=True)
        (self.vault_dir / "학습").mkdir(parents=True)
        (self.vault_dir / "프로젝트").mkdir(parents=True)

        self._orig_cfg = {
            k: getattr(config, k)
            for k in (
                "VAULT_ROOT",
                "APP_DATA_DIR",
                "SEARCH_INDEX_FILE",
                "SEARCH_CONFIG_FILE",
                "USE_REAL_RAG",
            )
        }
        config.VAULT_ROOT = self.vault_dir.resolve()
        config.APP_DATA_DIR = self.app_data.resolve()
        config.SEARCH_INDEX_FILE = (self.app_data / "cache" / "vault_index.sqlite").resolve()
        config.SEARCH_CONFIG_FILE = (self.app_data / "search-config.json").resolve()
        config.USE_REAL_RAG = False

        self.vault = VaultService()
        self.index = SearchIndex(self.vault)
        self.bridge = RagBridge(self.vault)

    def tearDown(self) -> None:
        for k, v in self._orig_cfg.items():
            setattr(config, k, v)
        self._tmp_vault.cleanup()
        self._tmp_app.cleanup()

    def _write_note(self, rel: str, content: str) -> Path:
        fp = self.vault_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
        return fp

    def test_korean_trigram_and_particle_normalization(self) -> None:
        self._write_note(
            "기술/Perf.md",
            "---\ntitle: 렌더링 튜닝\ntags: [perf]\n---\n\n"
            "이번 작업에서 성능최적화를 진행했다. 또한 WebGL을 활용하여 프레임 속도를 개선했다.\n",
        )
        self._write_note(
            "학습/History.md",
            "---\ntitle: 한국사 요약\ntags: [history]\n---\n\n"
            "조선 후기 실학 사상의 전개와 대동법 시행 과정.\n",
        )
        self.vault.invalidate_index()
        res_comp = self.index.search("최적화", mode="hybrid")
        self.assertEqual(res_comp["results"][0]["path"], "기술/Perf.md")

        # Mixed ASCII + Korean particle normalization ("WebGL을" -> "webgl")
        self.assertEqual(semantic_local.normalize_ko_token("WebGL을"), "webgl")
        self.assertEqual(semantic_local.normalize_ko_token("최적화를"), "최적화")
        self.assertEqual(semantic_local.normalize_ko_token("Three.js에서"), "three.js")

        res_webgl = self.index.search("WebGL", mode="text")
        self.assertEqual(res_webgl["results"][0]["path"], "기술/Perf.md")

    def test_vault_alias_auto_extraction_all_three_sources(self) -> None:
        # 1) Frontmatter alias
        self._write_note(
            "프로젝트/StratumCore.md",
            "---\ntitle: Stratum 엔진\naliases: [로컬OS, 스트라텀코어]\ntags: [wiki]\n---\n\n"
            "본 문서는 [[Stratum|옵시디언 넥스트]] 설계와 지식 그래프(Knowledge Graph) 구조를 다룬다.\n"
            "또한 Retrieval Augmented Generation (RAG) 파이프라인을 포함한다.\n",
        )
        self._write_note(
            "프로젝트/Stratum.md",
            "---\ntitle: Stratum 앱\ntags: [app]\n---\n\n"
            "데스크톱 애플리케이션 아키텍처 개요.\n",
        )
        self._write_note(
            "학습/Math.md",
            "---\ntitle: 미적분학\ntags: [math]\n---\n\n"
            "극한과 연속성 그리고 미분가능성 정리.\n",
        )
        self.vault.invalidate_index()

        # Frontmatter alias search
        r_fm = self.index.search("로컬OS", mode="hybrid")
        self.assertEqual(r_fm["results"][0]["path"], "프로젝트/StratumCore.md")

        # Piped wikilink alias search
        r_wl = self.index.search("옵시디언 넥스트", mode="hybrid")
        top_wl = [it["path"] for it in r_wl["results"][:2]]
        self.assertIn("프로젝트/Stratum.md", top_wl)

        # Bilingual parenthetical gloss search (Korean <-> English)
        r_gl = self.index.search("Knowledge Graph", mode="hybrid")
        self.assertEqual(r_gl["results"][0]["path"], "프로젝트/StratumCore.md")

        # Acronym gloss search
        r_ac = self.index.search("RAG", mode="hybrid")
        self.assertEqual(r_ac["results"][0]["path"], "프로젝트/StratumCore.md")

    def test_lsa_vocabulary_mismatch_semantic_ranking(self) -> None:
        # Craft a small corpus (>= 6 docs) with shared latent cluster A (graphics/perf)
        # NoteA uses Three.js/InstancedMesh/드로우콜/쉐이더 (NO literal "WebGL" or "렌더링")
        self._write_note(
            "기술/NoteA.md",
            "---\ntitle: 인스턴스 메쉬 배치\ntags: [graphics]\n---\n\n"
            "Three.js InstancedMesh 버퍼를 묶어 드로우콜을 줄이고 FPS 병목을 제거한다. GPU 쉐이더 최적화.\n",
        )
        # Bridge doc linking both vocabularies ("WebGL 렌더링" + "Three.js InstancedMesh 드로우콜 FPS")
        self._write_note(
            "기술/NoteB.md",
            "---\ntitle: WebGL 렌더링 파이프라인\ntags: [graphics]\n---\n\n"
            "WebGL 렌더링에서 FPS 저하는 드로우콜과 쉐이더 병목이 원인이며 InstancedMesh 기법으로 해결한다.\n",
        )
        # Another graphics cluster doc reinforcing co-occurrence
        self._write_note(
            "기술/NoteB2.md",
            "---\ntitle: GPU 프레임 버퍼\ntags: [graphics]\n---\n\n"
            "WebGL 렌더링 시 쉐이더 컴파일과 드로우콜 배칭이 FPS 안정화의 핵심이다.\n",
        )
        # Unrelated docs
        self._write_note(
            "학습/NoteC.md",
            "---\ntitle: 영어 문법\ntags: [english]\n---\n\n"
            "영어 단어 암기와 관계대명사 문법 문제 풀이 및 독해 전략 정리.\n",
        )
        self._write_note(
            "학습/NoteD.md",
            "---\ntitle: 화학 결합\ntags: [chem]\n---\n\n"
            "이온 결합과 공유 결합의 전기음성도 차이 및 분자 기하 구조.\n",
        )
        self._write_note(
            "학습/NoteE.md",
            "---\ntitle: 세계사 연표\ntags: [history]\n---\n\n"
            "산업혁명과 시민혁명의 배경, 유럽 의회 정치 발전 과정.\n",
        )
        self._write_note(
            "학습/NoteF.md",
            "---\ntitle: 생명과학 세포\ntags: [bio]\n---\n\n"
            "세포막의 인지질 이중층 구조와 삼투압 물질 수송 원리.\n",
        )
        self.vault.invalidate_index()
        self.index.sync_vault(include_past=False, force_refit_lsa=True)

        res = self.index.search("WebGL 렌더링", mode="hybrid", use_graph=False)
        self.assertEqual(res["mode"], "hybrid")
        self.assertIn("LSA", res["engine"])
        paths = [it["path"] for it in res["results"]]
        self.assertIn("기술/NoteA.md", paths)
        rank_a = paths.index("기술/NoteA.md")
        if "학습/NoteC.md" in paths:
            self.assertLess(rank_a, paths.index("학습/NoteC.md"))
        else:
            self.assertLess(rank_a, 4)

    def test_2hop_graph_ppr_and_bridge_paths(self) -> None:
        self._write_note(
            "프로젝트/Seed.md",
            "---\ntitle: 시드 문서\ntags: [alpha]\n---\n\n"
            "양자알고리즘 유니크키워드 설명. 다음 문서 [[HopOne]] 참조.\n",
        )
        self._write_note(
            "프로젝트/HopOne.md",
            "---\ntitle: 중간 연결\ntags: [beta]\n---\n\n"
            "실험 노트 요약. 상세 결과는 [[HopTwo]]에 기록함.\n",
        )
        self._write_note(
            "프로젝트/HopTwo.md",
            "---\ntitle: 최종 타깃\ntags: [gamma]\n---\n\n"
            "측정 수치와 결론 정리.\n",
        )
        self._write_note(
            "학습/Unrelated.md",
            "---\ntitle: 무관 노트\ntags: [misc]\n---\n\n"
            "오늘 식단과 운동 루틴 기록.\n",
        )
        self.vault.invalidate_index()
        self.vault.ensure_link_index(force=True)

        res_on = self.index.search("유니크키워드", mode="hybrid", use_graph=True)
        self.assertEqual(res_on["mode"], "hybrid")
        by_path = {it["path"]: it for it in res_on["results"]}
        self.assertIn("프로젝트/HopOne.md", by_path)
        self.assertIn("프로젝트/HopTwo.md", by_path)
        self.assertTrue(by_path["프로젝트/HopOne.md"]["graph_boosted"] or by_path["프로젝트/HopTwo.md"]["graph_boosted"])
        self.assertGreater(len(res_on["bridge_paths"]), 0)
        self.assertIn(res_on["bridge_paths"][0]["hops"], (1, 2))
        self.assertGreaterEqual(len(res_on["bridge_paths"][0]["nodes"]), 2)

        res_off = self.index.search("유니크키워드", mode="hybrid", use_graph=False)
        self.assertEqual(res_off["bridge_paths"], [])
        for it in res_off["results"]:
            self.assertFalse(it["graph_boosted"])

    def test_folding_in_incremental_sync_and_numpy_absent_fallback(self) -> None:
        topics = [
            ("기술/D1.md", "그래픽스", "Three.js InstancedMesh 쉐이더 최적화"),
            ("기술/D2.md", "그래픽스", "WebGL 드로우콜 배칭 FPS 개선"),
            ("기술/D3.md", "데이터베이스", "SQLite FTS5 BM25 인덱스 튜닝"),
            ("기술/D4.md", "데이터베이스", "WAL 저널 모드 동시성 읽기 최적화"),
            ("학습/D5.md", "수학", "미적분 극한 도함수 적분 공식"),
            ("학습/D6.md", "수학", "선형대수 고유값 행렬 분해 SVD"),
        ]
        for rel, tag, text in topics:
            self._write_note(rel, f"---\ntitle: {Path(rel).stem}\ntags: [{tag}]\n---\n\n{text}\n")
        self.vault.invalidate_index()
        self.index.sync_vault(include_past=False, force_refit_lsa=True)

        # Single-note edit uses O(1) fold_in_note without calling fit_and_persist
        self._write_note(
            "기술/D1.md",
            "---\ntitle: D1\ntags: [그래픽스]\n---\n\n"
            "Three.js InstancedMesh 쉐이더 최적화. 신규추가토큰델타 테스트.\n",
        )
        with patch.object(self.index._lsa, "fit_and_persist", side_effect=AssertionError("should fold in, not refit")):
            self.index.sync_note("기술/D1.md")

        res_after = self.index.search("신규추가토큰델타", mode="hybrid")
        self.assertEqual(res_after["results"][0]["path"], "기술/D1.md")

        # NumPy unavailable -> cleanly falls back to BM25F + Trigram + Alias + Graph PPR
        with patch.object(semantic_local, "has_numpy", return_value=False):
            self.index._lsa.clear_cache()
            res_fb = self.index.search("InstancedMesh", mode="hybrid")
            self.assertEqual(res_fb["mode"], "hybrid")
            self.assertIn("FTS5", res_fb["engine"])
            self.assertEqual(res_fb["results"][0]["path"], "기술/D1.md")

    def test_section_heading_and_line_precision(self) -> None:
        self._write_note(
            "기술/Multi.md",
            "---\ntitle: 멀티 섹션 노트\ntags: [arch]\n---\n\n"
            "도입 문장입니다.\n\n"
            "## 데이터베이스 설계\n\n"
            "스키마와 인덱스 설명.\n\n"
            "### 캐시 전략\n\n"
            "여기서 초고속인메모리캐시 기법을 적용한다.\n",
        )
        self.vault.invalidate_index()
        res = self.index.search("초고속인메모리캐시", mode="hybrid")
        hit = res["results"][0]
        self.assertEqual(hit["matched_section"], "캐시 전략")
        self.assertGreaterEqual(hit["line"], 8)

    def test_schema_v1_to_v2_auto_migration_preserves_note_vectors(self) -> None:
        db_path = config.SEARCH_INDEX_FILE
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(str(db_path))) as conn:
            conn.execute(
                "CREATE TABLE notes (rel_path TEXT PRIMARY KEY, mtime_ns INTEGER, size INTEGER, title TEXT, "
                "category TEXT, tags_json TEXT, summary TEXT, body TEXT, is_past INTEGER, date TEXT)"
            )
            conn.execute(
                "CREATE TABLE note_vectors (rel_path TEXT PRIMARY KEY, provider TEXT, model TEXT, "
                "mtime_ns INTEGER, dims INTEGER, vector_json TEXT)"
            )
            conn.execute(
                "CREATE VIRTUAL TABLE notes_fts USING fts5(rel_path UNINDEXED, title, tags, body, tokenize='unicode61')"
            )
            conn.execute(
                "INSERT INTO note_vectors VALUES ('기술/Keep.md', 'ollama', 'bge-m3', 123, 2, ?)",
                (json.dumps([0.6, 0.8]),),
            )
            conn.execute("PRAGMA user_version = 0")
            conn.commit()

        self._write_note(
            "기술/Keep.md",
            "---\ntitle: 보존 테스트\ntags: [test]\n---\n\n마이그레이션 확인 문장.\n",
        )
        self.vault.invalidate_index()
        idx = SearchIndex(self.vault)
        res = idx.search("마이그레이션", mode="hybrid")
        self.assertEqual(res["results"][0]["path"], "기술/Keep.md")

        with closing(sqlite3.connect(str(db_path))) as conn:
            ver = int(conn.execute("PRAGMA user_version").fetchone()[0])
            self.assertEqual(ver, SCHEMA_VERSION)
            vec_cnt = int(conn.execute("SELECT COUNT(*) FROM note_vectors WHERE rel_path='기술/Keep.md'").fetchone()[0])
            self.assertEqual(vec_cnt, 1)
            tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            for t in ("notes_fts_trigram", "note_sections", "term_aliases", "section_lsa", "lsa_model_meta"):
                self.assertIn(t, tables)

    def test_related_notes_uses_local_lsa(self) -> None:
        docs = [
            ("기술/G1.md", "graphics", "Three.js InstancedMesh WebGL 드로우콜 쉐이더 최적화"),
            ("기술/G2.md", "graphics", "WebGL 쉐이더 InstancedMesh 프레임 버퍼 최적화"),
            ("기술/G3.md", "graphics", "Three.js 카메라 레이캐스팅 쉐이더 최적화"),
            ("학습/L1.md", "english", "영어 단어 독해 문법 관계대명사"),
            ("학습/L2.md", "english", "영어 회화 발음 어휘 문법"),
            ("학습/L3.md", "history", "조선 시대 대동법 실학 농법"),
        ]
        for rel, tag, text in docs:
            self._write_note(rel, f"---\ntitle: {Path(rel).stem}\ntags: [{tag}]\n---\n\n{text}\n")
        self.vault.invalidate_index()
        self.bridge.search_index.sync_vault(include_past=False, force_refit_lsa=True)

        rel_res = self.bridge.get_related_notes("기술/G1.md", top_k=3)
        self.assertEqual(rel_res["source"], "local-lsa")
        self.assertGreater(len(rel_res["items"]), 0)
        self.assertIn(rel_res["items"][0]["path"], ("기술/G2.md", "기술/G3.md"))

    def test_mcp_search_wiki_trigram_and_cache_path(self) -> None:
        self._write_note(
            "기술/Compound.md",
            "---\ntitle: 복합어 테스트\ntags: [ko]\n---\n\n"
            "복잡한 분산시스템장애복구 절차를 기록했습니다.\n",
        )
        self.vault.invalidate_index()
        self.index.sync_vault(include_past=False)
        # Ensure DB lives at app_data/cache/vault_index.sqlite
        self.assertTrue((self.app_data / "cache" / "vault_index.sqlite").is_file())

        import mcp_server.server as mcp_srv

        with patch.dict(
            os.environ,
            {
                "STRATUM_VAULT": str(self.vault_dir),
                "STRATUM_APP_DATA_DIR": str(self.app_data),
                "STRATUM_SEARCH_INDEX_FILE": "",
            },
            clear=False,
        ):
            payload = json.loads(mcp_srv.search_wiki("장애복구", limit=5))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["engine"], "sqlite-fts5-trigram")
            self.assertEqual(payload["results"][0]["path"], "기술/Compound.md")

    def test_mcp_search_wiki_offline_lsa_semantic_ranking(self) -> None:
        self._write_note(
            "기술/NoteA.md",
            "---\ntitle: 인스턴스 메쉬 배치\ntags: [graphics]\n---\n\n"
            "Three.js InstancedMesh 버퍼를 묶어 드로우콜을 줄이고 FPS 병목을 제거한다. GPU 쉐이더 최적화.\n",
        )
        self._write_note(
            "기술/NoteB.md",
            "---\ntitle: WebGL 렌더링 파이프라인\ntags: [graphics]\n---\n\n"
            "WebGL 렌더링에서 FPS 저하는 드로우콜과 쉐이더 병목이 원인이며 InstancedMesh 기법으로 해결한다.\n",
        )
        self._write_note(
            "기술/NoteB2.md",
            "---\ntitle: GPU 프레임 버퍼\ntags: [graphics]\n---\n\n"
            "WebGL 렌더링 시 쉐이더 컴파일과 드로우콜 배칭이 FPS 안정화의 핵심이다.\n",
        )
        self._write_note("학습/NoteC.md", "---\ntitle: 영어 문법\ntags: [english]\n---\n\n영어 단어 암기와 관계대명사 문법.\n")
        self._write_note("학습/NoteD.md", "---\ntitle: 화학 결합\ntags: [chem]\n---\n\n이온 결합과 공유 결합의 차이.\n")
        self._write_note("학습/NoteE.md", "---\ntitle: 세계사 연표\ntags: [history]\n---\n\n산업혁명과 시민혁명 배경.\n")
        self._write_note("학습/NoteF.md", "---\ntitle: 생명과학 세포\ntags: [bio]\n---\n\n세포막 인지질 이중층 구조.\n")
        self.vault.invalidate_index()
        self.index.sync_vault(include_past=False, force_refit_lsa=True)

        import mcp_server.server as mcp_srv

        with patch.dict(
            os.environ,
            {
                "STRATUM_VAULT": str(self.vault_dir),
                "STRATUM_APP_DATA_DIR": str(self.app_data),
                "STRATUM_SEARCH_INDEX_FILE": "",
            },
            clear=False,
        ):
            payload = json.loads(mcp_srv.search_wiki("WebGL 렌더링", limit=5))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["mode"], "offline")
            self.assertIn("lsa", payload["engine"])
            paths = [r["path"] for r in payload["results"]]
            self.assertIn("기술/NoteA.md", paths)

    def test_mcp_search_wiki_live_http_bridge_and_vault_guard(self) -> None:
        self._write_note("기술/LiveDoc.md", "---\ntitle: 라이브 노트\ntags: [live]\n---\n\n오프라인 폴백 키워드.\n")
        self.vault.invalidate_index()
        self.index.sync_vault(include_past=False)

        import mcp_server.server as mcp_srv
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import threading

        class _SearchHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                if self.headers.get("X-Stratum-Token") != "mcp-live-tok":
                    self.send_response(401)
                    self.end_headers()
                    return
                body = json.dumps(
                    {
                        "mode": "hybrid",
                        "engine": "SQLite FTS5 + LSA + Graph RRF (Zero-Model)",
                        "query": "라이브 질의",
                        "results": [
                            {
                                "path": "기술/LiveDoc.md",
                                "title": "라이브 노트",
                                "category": "기술",
                                "matched_section": "개요",
                                "matched_chunk": "4-Signal live hit",
                                "line": 3,
                                "similarity": 0.72,
                                "rrf_score": 0.045,
                                "graph_boosted": True,
                            },
                            {
                                "path": "기술/password_secret.md",
                                "title": "민감",
                                "category": "기술",
                                "matched_chunk": "should be filtered",
                            },
                        ],
                        "bridge_paths": [{"hops": 1, "nodes": ["시드", "라이브 노트"]}],
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        httpd = HTTPServer(("127.0.0.1", 0), _SearchHandler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            rt_file = self.app_data / "runtime.json"
            # Case 1: matching vault_root -> uses live /api/search with bridge_paths & graph_boosted
            rt_file.write_text(
                json.dumps(
                    {
                        "base_url": f"http://127.0.0.1:{port}",
                        "token": "mcp-live-tok",
                        "vault_root": str(self.vault_dir),
                    }
                ),
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {
                    "STRATUM_VAULT": str(self.vault_dir),
                    "STRATUM_APP_DATA_DIR": str(self.app_data),
                    "STRATUM_SEARCH_INDEX_FILE": "",
                },
                clear=False,
            ):
                live_payload = json.loads(mcp_srv.search_wiki("라이브 질의", limit=5))
                self.assertTrue(live_payload["ok"])
                self.assertEqual(live_payload["mode"], "live")
                self.assertEqual(len(live_payload["results"]), 1)  # sensitive note filtered
                self.assertTrue(live_payload["results"][0]["graph_boosted"])
                self.assertEqual(len(live_payload["bridge_paths"]), 1)

            # Case 2: mismatched vault_root -> skips live HTTP and uses offline SQLite fallback
            other_vault = self.app_data / "other_vault"
            other_vault.mkdir(exist_ok=True)
            rt_file.write_text(
                json.dumps(
                    {
                        "base_url": f"http://127.0.0.1:{port}",
                        "token": "mcp-live-tok",
                        "vault_root": str(other_vault),
                    }
                ),
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {
                    "STRATUM_VAULT": str(self.vault_dir),
                    "STRATUM_APP_DATA_DIR": str(self.app_data),
                    "STRATUM_SEARCH_INDEX_FILE": "",
                },
                clear=False,
            ):
                off_payload = json.loads(mcp_srv.search_wiki("폴백", limit=5))
                self.assertTrue(off_payload["ok"])
                self.assertEqual(off_payload["mode"], "offline")
                self.assertEqual(off_payload["results"][0]["path"], "기술/LiveDoc.md")
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
