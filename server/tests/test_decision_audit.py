"""Isolated tests for Rev.8 Decision Audit Trail (decided_by, note, final_content, Timeline & Chronicle integration)."""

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


class TestDecisionAuditTrail(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_vault = tempfile.TemporaryDirectory()
        self.tmp_app_data = tempfile.TemporaryDirectory()
        self.tmp_backup = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp_vault.name)
        self.app_data = Path(self.tmp_app_data.name)
        self.backup_dir = Path(self.tmp_backup.name)

        (self.vault / "프로젝트").mkdir(parents=True)
        self.rel = "프로젝트/AuditTarget.md"
        (self.vault / self.rel).write_text(
            "---\ntitle: Audit Target\ncategory: 프로젝트\ntags: [audit]\n---\n\n# 본문\n초기 문장.\n",
            encoding="utf-8",
        )

        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "STRATUM_VAULT",
                "STRATUM_APP_DATA_DIR",
                "STRATUM_RECOVERY_DIR",
                "STRATUM_PROPOSALS_DIR",
                "STRATUM_PROPOSALS_BACKUP_DIR",
                "STRATUM_AUTOMATION_CONFIG_FILE",
                "STRATUM_AUTOMATION_LOG_FILE",
                "STRATUM_USE_RAG",
                "STRATUM_TOKEN",
            )
        }
        os.environ["STRATUM_VAULT"] = str(self.vault)
        os.environ["STRATUM_APP_DATA_DIR"] = str(self.app_data)
        os.environ["STRATUM_RECOVERY_DIR"] = str(self.app_data / "recovery")
        os.environ["STRATUM_PROPOSALS_DIR"] = str(self.app_data / "proposals")
        os.environ["STRATUM_PROPOSALS_BACKUP_DIR"] = str(self.backup_dir / "proposals")
        os.environ["STRATUM_AUTOMATION_CONFIG_FILE"] = str(self.app_data / "automation-config.json")
        os.environ["STRATUM_AUTOMATION_LOG_FILE"] = str(self.app_data / "automation-log.jsonl")
        os.environ["STRATUM_USE_RAG"] = "0"
        os.environ["STRATUM_TOKEN"] = ""

        from server import config, main as srv_main
        self._config = config
        self._srv = srv_main
        self._orig_cfg = {
            "VAULT_ROOT": config.VAULT_ROOT,
            "APP_DATA_DIR": config.APP_DATA_DIR,
            "RECOVERY_DIR": config.RECOVERY_DIR,
            "PROPOSALS_DIR": config.PROPOSALS_DIR,
            "PROPOSALS_BACKUP_DIR": config.PROPOSALS_BACKUP_DIR,
            "AUTOMATION_CONFIG_FILE": config.AUTOMATION_CONFIG_FILE,
            "AUTOMATION_LOG_FILE": config.AUTOMATION_LOG_FILE,
            "USE_REAL_RAG": config.USE_REAL_RAG,
            "AUTH_TOKEN": config.AUTH_TOKEN,
        }
        config.VAULT_ROOT = self.vault.resolve()
        config.APP_DATA_DIR = self.app_data.resolve()
        config.RECOVERY_DIR = (self.app_data / "recovery").resolve()
        config.PROPOSALS_DIR = (self.app_data / "proposals").resolve()
        config.PROPOSALS_BACKUP_DIR = (self.backup_dir / "proposals").resolve()
        config.AUTOMATION_CONFIG_FILE = (self.app_data / "automation-config.json").resolve()
        config.AUTOMATION_LOG_FILE = (self.app_data / "automation-log.jsonl").resolve()
        config.USE_REAL_RAG = False
        config.ALLOW_INSECURE_NO_AUTH = True
        config.AUTH_TOKEN = ""
        config.AGENT_TOKEN = ""

        srv_main.vault_service._last_snapshot_ts.clear()
        srv_main.vault_service.invalidate_index()
        srv_main.graph_bridge.invalidate()
        srv_main.automation_service.reset_runtime_state()
        self.client = TestClient(srv_main.app)

    def tearDown(self) -> None:
        for attr, val in self._orig_cfg.items():
            setattr(self._config, attr, val)
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._srv.automation_service.reset_runtime_state()
        self.tmp_vault.cleanup()
        self.tmp_app_data.cleanup()
        self.tmp_backup.cleanup()

    def test_audit_trail_user_edit_reject_auto_timeline_and_chronicle(self) -> None:
        orig = (self.vault / self.rel).read_text(encoding="utf-8")

        # 1) AI proposal accepted WITH user edits + note
        ai_draft = orig + "AI 초안 문장.\n"
        user_final = orig + "사용자 보완 최종 문장.\n추가 근거 메모.\n"
        p_edit = self.client.post(
            "/api/proposals",
            json={"path": self.rel, "content": ai_draft, "reason": "결론 보강 제안", "require_review": True},
        ).json()["proposal"]

        acc = self.client.post(
            f"/api/proposals/{p_edit['id']}/accept",
            json={"note": "표현 다듬고 근거 추가", "final_content": user_final, "decided_by": "user"},
        )
        self.assertEqual(acc.status_code, 200)
        summary = acc.json()["proposal"]
        self.assertEqual(summary["decided_by"], "user")
        self.assertTrue(summary["decided_at"])
        self.assertTrue(summary["user_modified"])
        self.assertEqual(summary["resolution_note"], "표현 다듬고 근거 추가")
        self.assertEqual(summary["user_edit_stats"]["added"], 2)
        self.assertEqual(summary["user_edit_stats"]["removed"], 1)

        # AI proposed_content preserved separately from final_content; vault holds user_final
        detail = self.client.get(f"/api/proposals/{p_edit['id']}").json()
        self.assertEqual(detail["proposed_content"], ai_draft)
        self.assertEqual(detail["final_content"], user_final)
        self.assertGreaterEqual(len(detail["user_edit_diff_lines"]), 1)
        self.assertEqual((self.vault / self.rel).read_text(encoding="utf-8"), user_final)

        # 2) Rejected AI proposal records decided_by + decided_at + note
        p_rej = self.client.post(
            "/api/proposals",
            json={"path": self.rel, "content": user_final + "불필요 문장.\n", "reason": "거절 테스트", "require_review": True},
        ).json()["proposal"]
        rej = self.client.post(f"/api/proposals/{p_rej['id']}/reject", json={"note": "중복 내용"})
        self.assertEqual(rej.status_code, 200)
        self.assertEqual(rej.json()["proposal"]["decided_by"], "user")
        self.assertTrue(rej.json()["proposal"]["decided_at"])
        self.assertEqual(rej.json()["proposal"]["resolution_note"], "중복 내용")

        # 3) Low-risk auto-approved proposal records decided_by="auto" and user_modified=False
        p_auto = self.client.post(
            "/api/proposals",
            json={"path": self.rel, "content": user_final + "자동 승인 줄.\n", "reason": "소규모 추가"},
        )
        self.assertEqual(p_auto.status_code, 201)
        self.assertTrue(p_auto.json()["auto_approved"])
        auto_sum = p_auto.json()["proposal"]
        self.assertEqual(auto_sum["decided_by"], "auto")
        self.assertFalse(auto_sum["user_modified"])

        # 4) Unified document timeline includes all 3 proposal events
        tl = self.client.get(f"/api/notes/timeline?path={self.rel}").json()
        prop_events = [ev for ev in tl["events"] if ev["source"] == "proposal"]
        self.assertEqual(len(prop_events), 3)
        by_ref = {ev["ref"]: ev for ev in prop_events}
        self.assertTrue(by_ref[p_edit["id"]]["user_modified"])
        self.assertIn("수정 반영", by_ref[p_edit["id"]]["label"])
        self.assertIn("거절", by_ref[p_rej["id"]]["label"])
        self.assertIn("자동 승인", by_ref[auto_sum["id"]]["label"])

        # 5) Proposal timeline diff returns 3-way proposal_audit diffs
        diff_res = self.client.get(
            f"/api/notes/timeline/diff?path={self.rel}&source=proposal&ref={p_edit['id']}"
        )
        self.assertEqual(diff_res.status_code, 200)
        audit = diff_res.json()["proposal_audit"]
        self.assertTrue(audit["user_modified"])
        self.assertEqual(audit["decided_by"], "user")
        self.assertEqual(audit["resolution_note"], "표현 다듬고 근거 추가")
        self.assertEqual(audit["proposed_content"], ai_draft)
        self.assertEqual(audit["final_content"], user_final)
        self.assertGreaterEqual(len(audit["ai_diff_lines"]), 1)
        self.assertGreaterEqual(len(audit["user_edit_diff_lines"]), 1)
        self.assertGreaterEqual(len(audit["net_diff_lines"]), 1)

        # Invalid proposal ref rejected
        bad = self.client.get(f"/api/notes/timeline/diff?path={self.rel}&source=proposal&ref=../bad")
        self.assertEqual(bad.status_code, 400)

        # 6) Chronicle aggregates proposal_audit as 5th source and includes it in retrospective markdown
        chron = self.client.get("/api/chronicle?period=all").json()
        self.assertEqual(chron["summary"]["proposal_audit_count"], 3)
        pa_evs = [ev for ev in chron["events"] if ev["source"] == "proposal_audit"]
        self.assertEqual(len(pa_evs), 3)
        self.assertTrue(any("수정 반영 (+2/-1)" in ev["summary"] for ev in pa_evs))

        retro = self.client.post("/api/chronicle/retrospective", json={"period": "all", "save_to_vault": False}).json()
        self.assertIn("AI 제안 판단 기록", retro["markdown"])
        self.assertIn("[제안 판단]", retro["markdown"])

        # 7) Backup mirror received all proposal JSONs
        mirrored = list((self.backup_dir / "proposals").glob("*.json"))
        self.assertEqual(len(mirrored), 3)

        # 8) Renaming the note relinks proposal history & updates backup mirror
        ren = self.client.post(
            "/api/entries/rename",
            json={"old_path": self.rel, "new_path": "프로젝트/AuditTargetRenamed.md", "update_links": True},
        )
        self.assertEqual(ren.status_code, 200)
        self.assertEqual(ren.json()["updated_proposals_count"], 3)
        tl_after = self.client.get("/api/notes/timeline?path=프로젝트/AuditTargetRenamed.md").json()
        prop_after = [ev for ev in tl_after["events"] if ev["source"] == "proposal"]
        self.assertEqual(len(prop_after), 3)
        detail_after = self.client.get(f"/api/proposals/{p_edit['id']}").json()
        self.assertEqual(detail_after["path"], "프로젝트/AuditTargetRenamed.md")
        self.assertIn(self.rel, detail_after["previous_paths"])


if __name__ == "__main__":
    unittest.main()
