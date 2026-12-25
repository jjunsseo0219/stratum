"""Isolated tests for Phase 2-A pickle-handoff Kanban store, HTTP API, and MCP bridge."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

_ENV_LOG_DIR = os.environ.get("STRATUM_LOG_DIR", "").strip()
if _ENV_LOG_DIR and _ENV_LOG_DIR not in sys.path:
    sys.path.insert(0, _ENV_LOG_DIR)

try:
    if _ENV_LOG_DIR:
        import stratum_bridge  # type: ignore
    else:
        from mcp_server import stratum_bridge  # type: ignore
except ImportError:
    stratum_bridge = None  # type: ignore


@unittest.skipUnless(stratum_bridge is not None, "stratum_bridge not available")
class TestHandoffPhase2A(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_vault = tempfile.TemporaryDirectory()
        self.tmp_app_data = tempfile.TemporaryDirectory()
        self.tmp_handoff = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp_vault.name)
        self.app_data = Path(self.tmp_app_data.name)
        self.handoff = Path(self.tmp_handoff.name)

        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "STRATUM_VAULT",
                "STRATUM_APP_DATA_DIR",
                "STRATUM_HANDOFF_DIR",
                "STRATUM_PLUGIN_STATE_FILE",
                "STRATUM_USE_RAG",
                "STRATUM_TOKEN",
            )
        }
        os.environ["STRATUM_VAULT"] = str(self.vault)
        os.environ["STRATUM_APP_DATA_DIR"] = str(self.app_data)
        os.environ["STRATUM_HANDOFF_DIR"] = str(self.handoff)
        os.environ["STRATUM_PLUGIN_STATE_FILE"] = str(self.app_data / "plugin-state.json")
        os.environ["STRATUM_USE_RAG"] = "0"
        os.environ["STRATUM_TOKEN"] = ""

        from server import config, main as srv_main
        config.VAULT_ROOT = self.vault.resolve()
        config.APP_DATA_DIR = self.app_data.resolve()
        config.HANDOFF_DIR = self.handoff.resolve()
        config.PLUGIN_STATE_FILE = (self.app_data / "plugin-state.json").resolve()
        config.PLUGINS_DIR = (ROOT_DIR / "plugins").resolve()
        config.USE_REAL_RAG = False
        config.ALLOW_INSECURE_NO_AUTH = True
        config.AUTH_TOKEN = ""
        config.AGENT_TOKEN = ""

        self.srv_main = srv_main
        self.client = TestClient(srv_main.app)

    def tearDown(self) -> None:
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp_vault.cleanup()
        self.tmp_app_data.cleanup()
        self.tmp_handoff.cleanup()

    def test_handoff_plugin_manifest_valid(self) -> None:
        res = self.client.get("/api/plugins")
        self.assertEqual(res.status_code, 200)
        plugins = {p["id"]: p for p in res.json()["plugins"]}
        self.assertIn("pickle-handoff", plugins)
        self.assertTrue(plugins["pickle-handoff"]["valid"])
        self.assertFalse(plugins["pickle-handoff"]["default_enabled"])
        tog = self.client.post("/api/plugins/pickle-handoff/toggle", json={"enabled": True})
        self.assertEqual(tog.status_code, 200)
        self.assertTrue(tog.json()["plugin"]["enabled"])

    def test_handoff_crud_outbox_routing_and_done_move(self) -> None:
        self.srv_main.plugin_loader.set_enabled("pickle-handoff", True)
        created = self.client.post(
            "/api/handoff/cards",
            json={
                "title": "프로젝트 피드 점검",
                "assignee": "에이전트 B",
                "status": "대기",
                "area": "프로젝트",
                "priority": "높음",
                "summary": "모바일 카드 여백 확인",
                "link": "[[샘플_프로젝트_문서]]",
                "due_date": "2026-12-30",
                "body": "세부 체크 항목",
            },
        )
        self.assertEqual(created.status_code, 201)
        card = created.json()["card"]
        card_id = card["id"]
        self.assertEqual(card["box"], "from-gemini")
        orig_fp = Path(card["file_path"])
        self.assertTrue(orig_fp.is_file())
        md = orig_fp.read_text(encoding="utf-8")
        self.assertIn("작업:", md)
        self.assertIn("담당:", md)
        self.assertIn("우선순위:", md)

        # Transition to 확인 필요 -> reflected in /api/health
        rev = self.client.patch(
            f"/api/handoff/cards/{card_id}",
            json={"status": "확인 필요", "append_note": "검토 완료"},
        )
        self.assertEqual(rev.status_code, 200)
        self.assertEqual(self.client.get("/api/status").json()["review_handoffs"], 1)
        self.assertIn("검토 완료", rev.json()["card"]["body"])

        # Filter listing
        f_res = self.client.get("/api/handoff/cards", params={"assignee": "에이전트 B", "area": "프로젝트"}).json()
        self.assertEqual(len(f_res["cards"]), 1)

        # Transition to 완료 -> file moves to done/
        done = self.client.patch(f"/api/handoff/cards/{card_id}", json={"status": "완료"})
        self.assertEqual(done.status_code, 200)
        self.assertEqual(done.json()["card"]["box"], "done")
        self.assertFalse(orig_fp.exists())
        self.assertTrue(Path(done.json()["card"]["file_path"]).is_file())
        self.assertEqual(self.client.get("/api/status").json()["review_handoffs"], 0)

        # Delete
        self.assertEqual(self.client.delete(f"/api/handoff/cards/{card_id}").status_code, 200)
        self.assertEqual(len(self.client.get("/api/handoff/cards").json()["cards"]), 0)

    def test_stratum_bridge_handoff_offline_and_cross_compat(self) -> None:
        self.srv_main.plugin_loader.set_enabled("pickle-handoff", True)
        c = stratum_bridge.handoff_create(
            title="오프라인 테스트 카드",
            assignee="제미나이(안티그래비티)",
            status="대기",
            area="문서·위키",
            priority="보통",
            summary="브리지 호환성 확인",
            box="from-pickle",
        )
        self.assertTrue(c["ok"])
        self.assertEqual(c["mode"], "offline")
        cid = c["card"]["id"]
        self.assertEqual(c["card"]["box"], "from-pickle")

        u = stratum_bridge.handoff_update(cid, status="확인 필요", append_note="검수 요청")
        self.assertTrue(u["ok"])
        self.assertEqual(u["mode"], "offline")

        # Verify Stratum API reads the exact same offline card
        listed = self.client.get("/api/handoff/cards", params={"status": "확인 필요"}).json()
        self.assertEqual(len(listed["cards"]), 1)
        self.assertEqual(listed["cards"][0]["id"], cid)

        # Verify list_pending_reviews aggregates review_handoffs
        reviews = stratum_bridge.list_pending_reviews()
        self.assertEqual(reviews["counts"]["review_handoffs"], 1)

        # Complete via bridge -> moves to done/
        d = stratum_bridge.handoff_update(cid, status="완료")
        self.assertEqual(d["card"]["box"], "done")
        self.assertEqual(self.client.get("/api/status").json()["review_handoffs"], 0)


if __name__ == "__main__":
    unittest.main()
