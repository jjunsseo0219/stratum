"""Isolated tests for Stratum zero-maintenance automation worker & risk-based auto-approval gate."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from starlette.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _make_sample_pdf(dest: Path) -> None:
    dest.write_bytes(b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF\n")


def _make_sample_hwpx(dest: Path) -> None:
    sec_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
        'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">'
        "<hp:p><hp:run><hp:t>자동화 HWPX 변환 테스트 문단</hp:t></hp:run></hp:p>"
        "</hs:sec>"
    )
    with zipfile.ZipFile(str(dest), "w") as z:
        z.writestr("Contents/section0.xml", sec_xml)


class TestAutomationEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_vault = tempfile.TemporaryDirectory()
        self.tmp_app_data = tempfile.TemporaryDirectory()
        self.tmp_inbox = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp_vault.name)
        self.app_data = Path(self.tmp_app_data.name)
        self.inbox = Path(self.tmp_inbox.name)

        (self.vault / "인사이트").mkdir(parents=True)
        (self.vault / "내신").mkdir(parents=True)
        (self.vault / "프로젝트").mkdir(parents=True)
        (self.vault / "프로젝트" / "NormalNote.md").write_text(
            "---\ntitle: Normal Note\ncategory: 프로젝트\ntags: [test]\n---\n\n"
            + "\n".join(f"line {i}" for i in range(1, 21))
            + "\n",
            encoding="utf-8",
        )
        (self.vault / "프로젝트" / "_전체_허브.md").write_text(
            "---\ntitle: 허브\ncategory: 프로젝트\n---\n\n# 허브\n",
            encoding="utf-8",
        )

        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "STRATUM_VAULT",
                "STRATUM_APP_DATA_DIR",
                "STRATUM_RECOVERY_DIR",
                "STRATUM_PROPOSALS_DIR",
                "STRATUM_PLUGIN_STATE_FILE",
                "STRATUM_PLUGINS_DIR",
                "STRATUM_INBOX_DIR",
                "STRATUM_INBOX_INDEX_FILE",
                "STRATUM_CHAT_CONFIG_FILE",
                "STRATUM_AUTOMATION_CONFIG_FILE",
                "STRATUM_AUTOMATION_LOG_FILE",
                "STRATUM_AUTOMATION_WORKER",
                "STRATUM_USE_RAG",
                "STRATUM_TOKEN",
            )
        }
        os.environ["STRATUM_VAULT"] = str(self.vault)
        os.environ["STRATUM_APP_DATA_DIR"] = str(self.app_data)
        os.environ["STRATUM_RECOVERY_DIR"] = str(self.app_data / "recovery")
        os.environ["STRATUM_PROPOSALS_DIR"] = str(self.app_data / "proposals")
        os.environ["STRATUM_PLUGIN_STATE_FILE"] = str(self.app_data / "plugin-state.json")
        os.environ["STRATUM_PLUGINS_DIR"] = str(ROOT_DIR / "plugins")
        os.environ["STRATUM_USER_PLUGINS_DIR"] = str(self.app_data / "plugins")
        os.environ["STRATUM_INBOX_DIR"] = str(self.inbox)
        os.environ["STRATUM_INBOX_INDEX_FILE"] = str(self.app_data / "inbox-index.json")
        os.environ["STRATUM_CHAT_CONFIG_FILE"] = str(self.app_data / "chat-config.json")
        os.environ["STRATUM_AUTOMATION_CONFIG_FILE"] = str(self.app_data / "automation-config.json")
        os.environ["STRATUM_AUTOMATION_LOG_FILE"] = str(self.app_data / "automation-log.jsonl")
        os.environ["STRATUM_AUTOMATION_WORKER"] = "1"
        os.environ["STRATUM_USE_RAG"] = "0"
        os.environ["STRATUM_TOKEN"] = ""

        # Deterministic offline exam analysis
        (self.app_data / "chat-config.json").write_text(
            '{"cli_command":"nonexistent_stratum_cli_auto","extra_args":[],"model":""}',
            encoding="utf-8",
        )

        from server import config, main as srv_main
        self._config = config
        self._srv = srv_main
        self._orig_cfg = {
            "VAULT_ROOT": config.VAULT_ROOT,
            "APP_DATA_DIR": config.APP_DATA_DIR,
            "RECOVERY_DIR": config.RECOVERY_DIR,
            "PROPOSALS_DIR": config.PROPOSALS_DIR,
            "PLUGIN_STATE_FILE": config.PLUGIN_STATE_FILE,
            "PLUGINS_DIR": config.PLUGINS_DIR,
            "USER_PLUGINS_DIR": config.USER_PLUGINS_DIR,
            "INBOX_DIR": config.INBOX_DIR,
            "INBOX_INDEX_FILE": config.INBOX_INDEX_FILE,
            "CHAT_CONFIG_FILE": config.CHAT_CONFIG_FILE,
            "AUTOMATION_CONFIG_FILE": config.AUTOMATION_CONFIG_FILE,
            "AUTOMATION_LOG_FILE": config.AUTOMATION_LOG_FILE,
            "USE_REAL_RAG": config.USE_REAL_RAG,
            "AUTH_TOKEN": config.AUTH_TOKEN,
        }

        config.VAULT_ROOT = self.vault.resolve()
        config.APP_DATA_DIR = self.app_data.resolve()
        config.RECOVERY_DIR = (self.app_data / "recovery").resolve()
        config.PROPOSALS_DIR = (self.app_data / "proposals").resolve()
        config.PLUGIN_STATE_FILE = (self.app_data / "plugin-state.json").resolve()
        config.PLUGINS_DIR = (ROOT_DIR / "plugins").resolve()
        config.USER_PLUGINS_DIR = (self.app_data / "plugins").resolve()
        config.INBOX_DIR = self.inbox.resolve()
        config.INBOX_INDEX_FILE = (self.app_data / "inbox-index.json").resolve()
        config.CHAT_CONFIG_FILE = (self.app_data / "chat-config.json").resolve()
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
        self.tmp_inbox.cleanup()

    def test_proposal_risk_classification_and_auto_approve_gate(self) -> None:
        # 1) New normal note -> low risk -> auto-approved immediately
        r_new = self.client.post(
            "/api/proposals",
            json={
                "path": "인사이트/자동생성_노트.md",
                "content": "---\ntitle: 자동생성 노트\n---\n\n새 내용\n",
                "reason": "new note auto",
                "source": "mcp",
            },
        )
        self.assertEqual(r_new.status_code, 201)
        self.assertTrue(r_new.json()["auto_approved"])
        self.assertEqual(r_new.json()["proposal"]["risk_level"], "low")
        self.assertEqual(r_new.json()["proposal"]["status"], "accepted")
        self.assertTrue((self.vault / "인사이트" / "자동생성_노트.md").is_file())

        # 2) Small append edit -> low risk -> auto-approved + recovery snapshot saved
        norm_path = "프로젝트/NormalNote.md"
        orig = (self.vault / norm_path).read_text(encoding="utf-8")
        r_small = self.client.post(
            "/api/proposals",
            json={"path": norm_path, "content": orig + "small added line\n", "reason": "append"},
        )
        self.assertEqual(r_small.status_code, 201)
        self.assertTrue(r_small.json()["auto_approved"])
        self.assertEqual(r_small.json()["proposal"]["status"], "accepted")
        snaps = self.client.get(f"/api/recovery/list?path={norm_path}").json()["snapshots"]
        self.assertGreaterEqual(len(snaps), 1)

        # 3) Explicit require_review=True -> medium -> held pending
        cur = (self.vault / norm_path).read_text(encoding="utf-8")
        r_req = self.client.post(
            "/api/proposals",
            json={"path": norm_path, "content": cur + "review me\n", "require_review": True},
        )
        self.assertEqual(r_req.status_code, 201)
        self.assertFalse(r_req.json()["auto_approved"])
        self.assertEqual(r_req.json()["proposal"]["risk_level"], "medium")
        self.assertEqual(r_req.json()["proposal"]["status"], "pending")

        # 4) Meta `_` hub note -> high -> held pending
        hub_orig = (self.vault / "프로젝트" / "_전체_허브.md").read_text(encoding="utf-8")
        r_hub = self.client.post(
            "/api/proposals",
            json={"path": "프로젝트/_전체_허브.md", "content": hub_orig + "edit\n"},
        )
        self.assertFalse(r_hub.json()["auto_approved"])
        self.assertEqual(r_hub.json()["proposal"]["risk_level"], "high")
        self.assertEqual(r_hub.json()["proposal"]["status"], "pending")

        # 5) Frontmatter removal -> high -> held pending
        r_fm = self.client.post(
            "/api/proposals",
            json={"path": norm_path, "content": "# Frontmatter removed\nbody only\n"},
        )
        self.assertFalse(r_fm.json()["auto_approved"])
        self.assertEqual(r_fm.json()["proposal"]["risk_level"], "high")

        # 6) >30% line deletion -> high -> held pending
        fm_only = "---\ntitle: Normal Note\ncategory: 프로젝트\ntags: [test]\n---\n\nline 1\n"
        r_del = self.client.post("/api/proposals", json={"path": norm_path, "content": fm_only})
        self.assertFalse(r_del.json()["auto_approved"])
        self.assertEqual(r_del.json()["proposal"]["risk_level"], "high")

        # 7) Exceeding added threshold -> medium -> held pending
        self.client.post("/api/automation/config", json={"max_auto_approve_added_lines": 5})
        r_big = self.client.post(
            "/api/proposals",
            json={"path": norm_path, "content": cur + "".join(f"extra {i}\n" for i in range(10))},
        )
        self.assertFalse(r_big.json()["auto_approved"])
        self.assertEqual(r_big.json()["proposal"]["risk_level"], "medium")

        # 8) Protected folder -> medium -> held pending
        self.client.post("/api/automation/config", json={"protected_folders": ["내신"]})
        r_prot = self.client.post(
            "/api/proposals",
            json={"path": "내신/보호노트.md", "content": "---\ntitle: 보호\n---\n\n내용\n"},
        )
        self.assertFalse(r_prot.json()["auto_approved"])
        self.assertEqual(r_prot.json()["proposal"]["risk_level"], "medium")
        self.assertFalse((self.vault / "내신" / "보호노트.md").exists())

    def _install_mock_inbox_plugins(self) -> None:
        user_dir = self._config.USER_PLUGINS_DIR
        exam_dir = user_dir / "exam-analyzer"
        (exam_dir / "worker").mkdir(parents=True, exist_ok=True)
        (exam_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "id": "exam-analyzer",
                    "name": "Exam Mock",
                    "version": "0.1.0",
                    "permissions": ["vault:read", "vault:write", "inbox:process"],
                    "entry": {"backend": "worker/plugin.py"},
                    "inbox_config": {"subdir": "exam", "allowed_extensions": [".pdf", ".png"]},
                    "default_enabled": False,
                }
            ),
            encoding="utf-8",
        )
        (exam_dir / "worker" / "plugin.py").write_text(
            "from pathlib import Path\n"
            "def run_automation_cycle(ctx, cfg, force_immediate, discover_fn, append_event_fn):\n"
            "    counts = {'exams_submitted': 0, 'exams_analyzed': 0, 'exams_auto_approved': 0, 'errors': 0}\n"
            "    if not cfg.get('auto_process_exam'):\n"
            "        return counts\n"
            "    d = ctx.config.INBOX_DIR.resolve() / 'exam'\n"
            "    for fp in discover_fn(d, ('.pdf', '.png'), float(cfg.get('settle_sec', 2.5)), force_immediate):\n"
            "        sub = ctx.inbox_service.submit_file(str(fp), plugin_id='exam-analyzer', copy_to_inbox=False)\n"
            "        if not sub.get('duplicate'):\n"
            "            counts['exams_submitted'] += 1\n"
            "    for item in ctx.inbox_service.list_items('queued', 'exam-analyzer'):\n"
            "        iid = item['id']\n"
            "        fp = Path(item['inbox_path'])\n"
            "        if b'CORRUPT' in fp.read_bytes():\n"
            "            counts['errors'] += 1\n"
            "            ctx.inbox_service.update_item(iid, {'status': 'error', 'last_error': 'corrupt pdf'})\n"
            "            continue\n"
            "        note = f'내신/{fp.stem}_분석.md'\n"
            "        ctx.vault_service.save_note(note, '---\\nstatus: 확인 필요\\n---\\n\\nmock\\n', record_recovery=False)\n"
            "        ctx.inbox_service.update_item(iid, {'status': 'review_needed', 'output_note_path': note})\n"
            "        counts['exams_analyzed'] += 1\n"
            "        if cfg.get('auto_approve_exams'):\n"
            "            ctx.inbox_service.update_item(iid, {'status': 'approved'})\n"
            "            counts['exams_auto_approved'] += 1\n"
            "    return counts\n",
            encoding="utf-8",
        )
        off_dir = user_dir / "office-converter"
        (off_dir / "worker").mkdir(parents=True, exist_ok=True)
        (off_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "id": "office-converter",
                    "name": "Office Mock",
                    "version": "0.1.0",
                    "permissions": ["vault:read", "vault:write", "inbox:process"],
                    "entry": {"backend": "worker/plugin.py"},
                    "inbox_config": {"subdir": "office", "allowed_extensions": [".hwpx", ".csv"]},
                    "default_enabled": True,
                }
            ),
            encoding="utf-8",
        )
        (off_dir / "worker" / "plugin.py").write_text(
            "from pathlib import Path\n"
            "def run_automation_cycle(ctx, cfg, force_immediate, discover_fn, append_event_fn):\n"
            "    counts = {'office_submitted': 0, 'office_converted': 0, 'errors': 0}\n"
            "    if not cfg.get('auto_process_office'):\n"
            "        return counts\n"
            "    d = ctx.config.INBOX_DIR.resolve() / 'office'\n"
            "    for fp in discover_fn(d, ('.hwpx', '.csv'), float(cfg.get('settle_sec', 2.5)), force_immediate):\n"
            "        sub = ctx.inbox_service.submit_file(str(fp), plugin_id='office-converter', copy_to_inbox=False)\n"
            "        if not sub.get('duplicate'):\n"
            "            counts['office_submitted'] += 1\n"
            "    for item in ctx.inbox_service.list_items('queued', 'office-converter'):\n"
            "        iid = item['id']\n"
            "        fp = Path(item['inbox_path'])\n"
            "        note = f'converted/{fp.stem}.md'\n"
            "        ctx.vault_service.save_note(note, '---\\ntitle: mock\\n---\\n\\nconverted\\n', record_recovery=False)\n"
            "        ctx.inbox_service.update_item(iid, {'status': 'converted', 'output_note_path': note})\n"
            "        counts['office_converted'] += 1\n"
            "    return counts\n",
            encoding="utf-8",
        )
        self._srv.plugin_runtime.invalidate()

    def test_inbox_auto_worker_settle_exam_office_and_error_isolation(self) -> None:
        self._install_mock_inbox_plugins()
        self._srv.plugin_loader.set_enabled("exam-analyzer", True)
        exam_dir = self.inbox / "exam"
        office_dir = self.inbox / "office"
        exam_dir.mkdir(parents=True)
        office_dir.mkdir(parents=True)

        # Ignored files: 0-byte and .tmp
        (exam_dir / "empty.pdf").write_bytes(b"")
        (exam_dir / "syncing.pdf.tmp").write_bytes(b"%PDF-1.4\ntemp")
        (office_dir / "temp.csv.part").write_text("a,b\n1,2\n", encoding="utf-8")

        # Real files
        _make_sample_pdf(exam_dir / "auto_math.pdf")
        (office_dir / "budget.csv").write_text("항목,금액\n간식,5000\n", encoding="utf-8")
        _make_sample_hwpx(office_dir / "notice.hwpx")
        # Corrupted PDF to verify error isolation
        (exam_dir / "broken.pdf").write_bytes(b"NOT_A_REAL_PDF_CORRUPT")

        # Settle debounce: first non-immediate run records files but waits
        self.client.post("/api/automation/config", json={"settle_sec": 0.25, "auto_approve_exams": True})
        c1 = self.client.post("/api/automation/run-now", json={"force_immediate": False}).json()["cycle"]
        self.assertEqual(c1["exams_analyzed"], 0)
        self.assertEqual(c1["office_converted"], 0)

        # After settle_sec elapses, worker processes all valid files and isolates broken.pdf
        time.sleep(0.32)
        c2 = self.client.post("/api/automation/run-now", json={"force_immediate": False}).json()["cycle"]
        self.assertEqual(c2["exams_analyzed"], 1)
        self.assertEqual(c2["exams_auto_approved"], 1)
        self.assertEqual(c2["office_converted"], 2)
        self.assertEqual(c2["errors"], 1)

        # Confirm broken.pdf moved to status="error" and does NOT retry endlessly
        err_items = self.client.get("/api/inbox/items?status=error").json()["items"]
        self.assertEqual(len(err_items), 1)
        self.assertEqual(err_items[0]["filename"], "broken.pdf")
        self.assertTrue(err_items[0]["last_error"])

        c3 = self.client.post("/api/automation/run-now", json={"force_immediate": False}).json()["cycle"]
        self.assertEqual(c3["exams_analyzed"], 0)
        self.assertEqual(c3["office_converted"], 0)
        self.assertEqual(c3["errors"], 0)

        # Ignored temp/empty files were never registered
        all_items = self.client.get("/api/inbox/items?status=all").json()["items"]
        names = {it["filename"] for it in all_items}
        self.assertNotIn("empty.pdf", names)
        self.assertNotIn("syncing.pdf.tmp", names)
        self.assertNotIn("temp.csv.part", names)

    def test_offline_pending_proposal_sweep_and_conflict_handling(self) -> None:
        # Simulate offline-queued low-risk proposal (clean)
        p_ok = self._srv.proposal_store.create_proposal(
            "인사이트/오프라인_신규.md",
            "---\ntitle: 오프라인 신규\n---\n\n자동 승인 대상\n",
            reason="offline queued",
            source="mcp",
            require_review=False,
        )

        # Simulate offline-queued proposal whose target file later changed (conflict)
        norm_rel = "프로젝트/NormalNote.md"
        orig = (self.vault / norm_rel).read_text(encoding="utf-8")
        p_conf = self._srv.proposal_store.create_proposal(
            norm_rel,
            orig + "conflicting line\n",
            reason="stale offline",
            source="mcp",
            require_review=False,
        )
        (self.vault / norm_rel).write_text(orig + "concurrent external change\n", encoding="utf-8")

        res = self.client.post("/api/automation/run-now", json={"force_immediate": True}).json()
        self.assertEqual(res["cycle"]["proposals_auto_approved"], 1)
        self.assertEqual(res["cycle"]["proposals_held"], 1)

        self.assertEqual(self.client.get(f"/api/proposals/{p_ok['id']}").json()["status"], "accepted")
        conf_detail = self.client.get(f"/api/proposals/{p_conf['id']}").json()
        self.assertEqual(conf_detail["status"], "pending")
        self.assertIn("충돌", conf_detail["resolution_note"])

    def test_automation_api_config_validation_and_lifespan(self) -> None:
        upd = self.client.post(
            "/api/automation/config",
            json={
                "poll_interval_sec": 0.1,  # clamped to 1.0
                "settle_sec": 999.0,  # clamped to 60.0
                "max_auto_approve_added_lines": 5000,  # clamped to 2000
                "max_auto_approve_removed_lines": -3,  # clamped to 0
                "office_default_category": "잘못된카테고리",  # fallback to converted
            },
        )
        self.assertEqual(upd.status_code, 200)
        cfg = upd.json()["config"]
        self.assertEqual(cfg["poll_interval_sec"], 1.0)
        self.assertEqual(cfg["settle_sec"], 60.0)
        self.assertEqual(cfg["max_auto_approve_added_lines"], 2000)
        self.assertEqual(cfg["max_auto_approve_removed_lines"], 0)
        self.assertEqual(cfg["office_default_category"], "converted")

        # Persisted file exists
        self.assertTrue((self.app_data / "automation-config.json").is_file())
        saved = json.loads((self.app_data / "automation-config.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["poll_interval_sec"], 1.0)

        # Lifespan starts and stops worker cleanly
        with TestClient(self._srv.app) as live_client:
            h = live_client.get("/api/status").json()
            self.assertTrue(h["automation"]["worker_running"])
            st = live_client.get("/api/automation/status").json()
            self.assertTrue(st["worker_running"])
        self.assertFalse(self._srv.automation_service.is_running())


if __name__ == "__main__":
    unittest.main()
