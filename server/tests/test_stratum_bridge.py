"""Isolated tests for optional external stratum_bridge.py (offline fallback & live HTTP)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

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
class TestStratumBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_vault = tempfile.TemporaryDirectory()
        self.tmp_app_data = tempfile.TemporaryDirectory()
        self.tmp_inbox = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp_vault.name)
        self.app_data = Path(self.tmp_app_data.name)
        self.inbox = Path(self.tmp_inbox.name)

        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "STRATUM_VAULT",
                "STRATUM_APP_DATA_DIR",
                "STRATUM_INBOX_DIR",
                "STRATUM_HANDOFF_DIR",
                "STRATUM_PROPOSALS_DIR",
                "STRATUM_INBOX_INDEX_FILE",
                "STRATUM_AUTOMATION_CONFIG_FILE",
                "STRATUM_AUTOMATION_LOG_FILE",
                "STRATUM_SEARCH_INDEX_FILE",
            )
        }
        for k in (
            "STRATUM_PROPOSALS_DIR",
            "STRATUM_INBOX_INDEX_FILE",
            "STRATUM_AUTOMATION_CONFIG_FILE",
            "STRATUM_AUTOMATION_LOG_FILE",
            "STRATUM_SEARCH_INDEX_FILE",
        ):
            os.environ.pop(k, None)
        os.environ["STRATUM_VAULT"] = str(self.vault)
        os.environ["STRATUM_APP_DATA_DIR"] = str(self.app_data)
        os.environ["STRATUM_INBOX_DIR"] = str(self.inbox)

        (self.vault / "내신").mkdir(parents=True)
        (self.vault / "내신" / "draft_exam.md").write_text(
            "---\ntitle: 시험지 분석 초안\nstatus: 확인 필요\n---\n\n# 분석\n초안 내용\n",
            encoding="utf-8",
        )
        (self.vault / "내신" / "normal.md").write_text(
            "---\ntitle: 일반 노트\n---\n\n본문\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp_vault.cleanup()
        self.tmp_app_data.cleanup()
        self.tmp_inbox.cleanup()

    def test_offline_graceful_fallback_and_proposal_store_compat(self) -> None:
        from server import config
        from server.proposals import ProposalStore
        from server.vault_service import VaultService

        # 1. open_note offline graceful
        opened = stratum_bridge.open_note(str(self.vault / "내신" / "normal.md"), line=2)
        self.assertTrue(opened["ok"])
        self.assertEqual(opened["mode"], "offline")
        self.assertFalse(opened["opened_in_app"])
        self.assertEqual(opened["path"], "내신/normal.md")

        # 2. propose_edit offline writes schema compatible with Stratum ProposalStore
        proposed = stratum_bridge.propose_edit(
            "내신/normal.md",
            "---\ntitle: 일반 노트\n---\n\n본문\n수정 제안 줄\n",
            reason="bridge offline test",
        )
        self.assertTrue(proposed["ok"])
        self.assertEqual(proposed["mode"], "offline")
        prop_id = proposed["proposal"]["id"]

        # 3. inbox_submit offline + SHA-256 dedup (files must live inside INBOX_DIR)
        src_dir = self.inbox / "exam"
        src_dir.mkdir(parents=True, exist_ok=True)
        f1 = src_dir / "exam1.pdf"
        f1.write_bytes(b"%PDF-1.4\n%offline-bridge\n")
        f2 = src_dir / "exam1_copy.pdf"
        f2.write_bytes(b"%PDF-1.4\n%offline-bridge\n")

        s1 = stratum_bridge.inbox_submit(str(f1), "exam-analyzer")
        self.assertTrue(s1["ok"])
        self.assertEqual(s1["mode"], "offline")
        self.assertFalse(s1["duplicate"])

        s2 = stratum_bridge.inbox_submit(str(f2), "exam-analyzer")
        self.assertTrue(s2["ok"])
        self.assertTrue(s2["duplicate"])

        # 4. list_pending_reviews aggregates proposals + inbox + 확인 필요 notes
        reviews = stratum_bridge.list_pending_reviews()
        self.assertTrue(reviews["ok"])
        self.assertEqual(reviews["mode"], "offline")
        self.assertEqual(reviews["counts"]["pending_proposals"], 1)
        self.assertEqual(reviews["counts"]["queued_inbox"], 1)
        self.assertEqual(reviews["counts"]["review_notes"], 1)
        self.assertEqual(reviews["review_notes"][0]["path"], "내신/draft_exam.md")

        # 5. Cross-verify ProposalStore can load and accept the offline-created proposal
        orig_vault, orig_props, orig_rec = config.VAULT_ROOT, config.PROPOSALS_DIR, config.RECOVERY_DIR
        config.VAULT_ROOT = self.vault.resolve()
        config.PROPOSALS_DIR = stratum_bridge.get_proposals_dir()
        config.RECOVERY_DIR = (stratum_bridge.get_vault_data_dir() / "recovery").resolve()
        try:
            store = ProposalStore(VaultService())
            loaded = store.get_proposal(prop_id)
            self.assertEqual(loaded["path"], "내신/normal.md")
            acc = store.accept_proposal(prop_id)
            self.assertEqual(acc["proposal"]["status"], "accepted")
            self.assertIn("수정 제안 줄", (self.vault / "내신" / "normal.md").read_text(encoding="utf-8"))
        finally:
            config.VAULT_ROOT, config.PROPOSALS_DIR, config.RECOVERY_DIR = orig_vault, orig_props, orig_rec

    def test_live_http_bridge_with_runtime_json(self) -> None:
        recorded: list[tuple[str, str, str]] = []
        token = "bridge-live-token"

        class StubHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def _send_json(self, code: int, payload: dict) -> None:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _check_tok(self) -> bool:
                return self.headers.get("X-Stratum-Token") == token

            def do_GET(self) -> None:  # noqa: N802
                if not self._check_tok():
                    self._send_json(401, {"error": "Unauthorized"})
                    return
                recorded.append(("GET", self.path, self.headers.get("X-Stratum-Token", "")))
                if self.path.startswith("/api/proposals"):
                    self._send_json(200, {"proposals": [{"id": "prop_live"}], "pending_count": 1})
                elif self.path.startswith("/api/inbox/items"):
                    self._send_json(200, {"items": [{"id": "inb_live"}], "queued_count": 1})
                elif self.path.startswith("/api/handoff/cards"):
                    self._send_json(200, {"cards": [{"id": "ho_live"}], "review_count": 1})
                else:
                    self._send_json(404, {"error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                if not self._check_tok():
                    self._send_json(401, {"error": "Unauthorized"})
                    return
                recorded.append(("POST", self.path, self.headers.get("X-Stratum-Token", "")))
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                if self.path == "/api/ui/open-note":
                    self._send_json(200, {"ok": True})
                elif self.path == "/api/proposals":
                    self._send_json(201, {"ok": True, "proposal": {"id": "prop_live", "status": "pending"}})
                elif self.path == "/api/inbox/submit":
                    self._send_json(201, {"ok": True, "duplicate": False, "item": {"id": "inb_live"}})
                else:
                    self._send_json(404, {"error": "not found"})

        server = HTTPServer(("127.0.0.1", 0), StubHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            rt_file = self.app_data / "runtime.json"
            rt_file.write_text(
                json.dumps({
                    "app": "stratum",
                    "base_url": f"http://127.0.0.1:{port}",
                    "token": token,
                    "vault_root": str(self.vault),
                }),
                encoding="utf-8",
            )

            self.assertEqual(stratum_bridge.open_note("내신/normal.md", line=3)["mode"], "live")
            self.assertEqual(stratum_bridge.propose_edit("내신/normal.md", "# hi", "r")["mode"], "live")
            reviews = stratum_bridge.list_pending_reviews()
            self.assertEqual(reviews["mode"], "live")
            self.assertEqual(reviews["counts"]["pending_proposals"], 1)
            self.assertEqual(reviews["counts"]["queued_inbox"], 1)
            self.assertEqual(reviews["counts"]["review_handoffs"], 1)

            live_exam_dir = self.inbox / "exam"
            live_exam_dir.mkdir(parents=True, exist_ok=True)
            f = live_exam_dir / "live.pdf"
            f.write_bytes(b"%PDF-1.4\n%live\n")
            sub = stratum_bridge.inbox_submit(str(f), "exam-analyzer")
            self.assertEqual(sub["mode"], "live")

            self.assertTrue(all(tok == token for _, _, tok in recorded))
            self.assertEqual(len(recorded), 6)
        finally:
            server.shutdown()
            server.server_close()

    def test_agent_loop_tools_offline_and_live(self) -> None:
        # Offline: handoff_list filters properly; exam_analyze & office_convert queue cleanly; vault_lint reports offline
        os.environ["STRATUM_HANDOFF_DIR"] = str(self.app_data / "handoff")
        stratum_bridge.handoff_create(
            title="에이전트 B 요청 작업",
            assignee="에이전트 A",
            status="대기",
            area="문서·위키",
        )
        stratum_bridge.handoff_create(
            title="사용자 확인 작업",
            assignee="사용자",
            status="확인 필요",
            area="프로젝트",
        )
        gm = stratum_bridge.handoff_list(assignee="에이전트 A", status="대기")
        self.assertTrue(gm["ok"])
        self.assertEqual(gm["mode"], "offline")
        self.assertEqual(gm["count"], 1)
        self.assertEqual(gm["review_count"], 1)

        ex_dir = self.inbox / "exam"
        off_dir = self.inbox / "office"
        ex_dir.mkdir(parents=True, exist_ok=True)
        off_dir.mkdir(parents=True, exist_ok=True)
        pdf = ex_dir / "q.pdf"
        pdf.write_bytes(b"%PDF-1.4\n%q\n")
        ex = stratum_bridge.exam_analyze(file_path=str(pdf))
        self.assertTrue(ex["ok"])
        self.assertTrue(ex["queued_only"])
        self.assertEqual(ex["mode"], "offline")

        csv_f = off_dir / "t.csv"
        csv_f.write_text("a,b\n1,2\n", encoding="utf-8")
        oc = stratum_bridge.office_convert(file_path=str(csv_f))
        self.assertTrue(oc["ok"])
        self.assertTrue(oc["queued_only"])
        self.assertEqual(oc["mode"], "offline")

        lint_off = stratum_bridge.vault_lint()
        self.assertFalse(lint_off["ok"])
        self.assertEqual(lint_off["mode"], "offline")

        # Live stub verification for the 4 new tools
        token = "agent-loop-tok"

        class LoopHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def _send(self, code: int, payload: dict) -> None:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                if self.headers.get("X-Stratum-Token") != token:
                    self._send(401, {"error": "Unauthorized"})
                    return
                if self.path.startswith("/api/handoff/cards"):
                    self._send(200, {"cards": [{"id": "h1"}], "review_count": 2})
                elif self.path == "/api/lint":
                    self._send(200, {"total_checked": 10, "summary": {"broken_count": 0}})
                elif self.path.startswith("/api/automation/status"):
                    self._send(200, {"ok": True, "worker_running": True, "config": {"enabled": True}})
                else:
                    self._send(404, {"error": "nf"})

            def do_POST(self) -> None:  # noqa: N802
                if self.headers.get("X-Stratum-Token") != token:
                    self._send(401, {"error": "Unauthorized"})
                    return
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                if self.path == "/api/exam/analyze":
                    self._send(200, {"ok": True, "item": {"id": "e1"}})
                elif self.path == "/api/office/convert":
                    self._send(200, {"ok": True, "item": {"id": "o1"}})
                elif self.path == "/api/automation/run-now":
                    self._send(200, {"ok": True, "cycle": {"exams_analyzed": 1}})
                elif self.path == "/api/proposals":
                    self._send(201, {"ok": True, "auto_approved": False, "proposal": {"id": "p_rev", "status": "pending"}})
                else:
                    self._send(404, {"error": "nf"})

        server = HTTPServer(("127.0.0.1", 0), LoopHandler)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            (self.app_data / "runtime.json").write_text(
                json.dumps({"app": "stratum", "base_url": f"http://127.0.0.1:{port}", "token": token}),
                encoding="utf-8",
            )
            self.assertEqual(stratum_bridge.handoff_list()["mode"], "live")
            self.assertEqual(stratum_bridge.exam_analyze(item_id="e1")["mode"], "live")
            self.assertEqual(stratum_bridge.office_convert(item_id="o1")["mode"], "live")
            lint_live = stratum_bridge.vault_lint()
            self.assertTrue(lint_live["ok"])
            self.assertEqual(lint_live["total_checked"], 10)
            auto_st = stratum_bridge.automation_status()
            self.assertTrue(auto_st["ok"])
            self.assertEqual(auto_st["mode"], "live")
            self.assertTrue(auto_st["worker_running"])
            auto_run = stratum_bridge.automation_run_now()
            self.assertTrue(auto_run["ok"])
            self.assertEqual(auto_run["mode"], "live")
            prop_rev = stratum_bridge.propose_edit("내신/normal.md", "# manual", "r", require_review=True)
            self.assertTrue(prop_rev["ok"])
            self.assertFalse(prop_rev["auto_approved"])
        finally:
            server.shutdown()
            server.server_close()

    def test_automation_tools_offline(self) -> None:
        cfg_fp = stratum_bridge.get_automation_config_file()
        log_fp = stratum_bridge.get_automation_log_file()
        cfg_fp.parent.mkdir(parents=True, exist_ok=True)
        cfg_fp.write_text(
            json.dumps({"enabled": True, "poll_interval_sec": 7.0}),
            encoding="utf-8",
        )
        log_fp.write_text(
            json.dumps({"ts": "2026-12-24T09:00:00+09:00", "kind": "office_converted", "target": "a.csv", "detail": "ok"})
            + "\n",
            encoding="utf-8",
        )
        st = stratum_bridge.automation_status()
        self.assertTrue(st["ok"])
        self.assertEqual(st["mode"], "offline")
        self.assertFalse(st["worker_running"])
        self.assertEqual(st["config"]["poll_interval_sec"], 7.0)
        self.assertEqual(len(st["recent_events"]), 1)

        rn = stratum_bridge.automation_run_now()
        self.assertFalse(rn["ok"])
        self.assertEqual(rn["mode"], "offline")

        prop = stratum_bridge.propose_edit("내신/normal.md", "# offline", "r", require_review=True)
        self.assertTrue(prop["ok"])
        self.assertEqual(prop["mode"], "offline")
        self.assertTrue(prop["proposal"]["require_review"])

    def test_chronicle_tools_offline_and_live(self) -> None:
        (self.vault / "프로젝트").mkdir(parents=True, exist_ok=True)
        (self.vault / "프로젝트" / "Plan.md").write_text(
            "---\ntitle: 계획서\ncategory: 프로젝트\n---\n\n## 📝 변경 이력\n- **2026-12-20**: 연대기 기능 도입 확정.\n",
            encoding="utf-8",
        )
        ch_off = stratum_bridge.vault_chronicle(period="all")
        self.assertTrue(ch_off["ok"])
        self.assertEqual(ch_off["mode"], "offline")
        self.assertEqual(ch_off["summary"]["changelog_count"], 1)

        # record_direct_edit writes audit JSON & appears in offline chronicle
        rec = stratum_bridge.record_direct_edit(
            path="프로젝트/Plan.md",
            base_content="# old\n",
            final_content="# old\n# new\n",
            reason="upsert direct test",
            source="upsert_wiki_note",
            mode="merged",
        )
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["proposal"]["source"], "upsert_wiki_note")
        ch_after = stratum_bridge.vault_chronicle(period="all")
        self.assertEqual(ch_after["summary"]["proposal_audit_count"], 1)

        rep_off = stratum_bridge.generate_chronicle_report(period="all", save_to_vault=True)
        self.assertTrue(rep_off["ok"])
        self.assertEqual(rep_off["mode"], "offline")
        # Offline fallback routes through ProposalStore rather than overwriting vault directly.
        self.assertFalse(rep_off["saved"])
        self.assertTrue(rep_off["proposed"])
        self.assertEqual(rep_off["proposal"]["status"], "pending")
        self.assertFalse((self.vault / rep_off["suggested_path"]).exists())

        token = "chron-tok"

        class ChronHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def _send(self, code: int, payload: dict) -> None:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                if self.headers.get("X-Stratum-Token") != token:
                    self._send(401, {"error": "Unauthorized"})
                    return
                if self.path.startswith("/api/chronicle"):
                    self._send(200, {"ok": True, "summary": {"total_events": 4}})
                else:
                    self._send(404, {"error": "nf"})

            def do_POST(self) -> None:  # noqa: N802
                if self.headers.get("X-Stratum-Token") != token:
                    self._send(401, {"error": "Unauthorized"})
                    return
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                if self.path == "/api/chronicle/retrospective":
                    self._send(200, {"ok": True, "saved": False, "markdown": "# hi"})
                else:
                    self._send(404, {"error": "nf"})

        server = HTTPServer(("127.0.0.1", 0), ChronHandler)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            (self.app_data / "runtime.json").write_text(
                json.dumps({"app": "stratum", "base_url": f"http://127.0.0.1:{port}", "token": token}),
                encoding="utf-8",
            )
            self.assertEqual(stratum_bridge.vault_chronicle(period="all")["mode"], "live")
            self.assertEqual(stratum_bridge.generate_chronicle_report(period="all")["mode"], "live")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
