"""Isolated tests for Phase 1-C exam-analyzer plugin (scan, extract, grayscale compress, approve)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

import fitz  # PyMuPDF
from PIL import Image
from starlette.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _create_sample_color_pdf(dest: Path) -> None:
    doc = fitz.open()
    try:
        p1 = doc.new_page(width=595, height=842)
        p1.draw_rect(fitz.Rect(20, 20, 575, 220), color=(0.2, 0.4, 0.9), fill=(0.85, 0.9, 1.0))
        p1.insert_text(
            (40, 80),
            "2026 Midterm Exam - Quadratic Equations and Discriminant Analysis Question 1.",
            fontsize=14,
            color=(0.1, 0.1, 0.1),
        )
        p2 = doc.new_page(width=595, height=842)
        p2.draw_circle((300, 300), 120, color=(0.9, 0.2, 0.2), fill=(1.0, 0.85, 0.85))
        p2.insert_text(
            (40, 80),
            "Essay Question 2: Explain the geometric meaning of vertex and axis of symmetry.",
            fontsize=13,
        )
        doc.save(str(dest))
    finally:
        doc.close()


class TestExamPhase1C(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_vault = tempfile.TemporaryDirectory()
        self.tmp_app_data = tempfile.TemporaryDirectory()
        self.tmp_inbox = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp_vault.name)
        self.app_data = Path(self.tmp_app_data.name)
        self.inbox = Path(self.tmp_inbox.name)

        (self.vault / "내신").mkdir(parents=True)
        (self.vault / "내신" / "수학 이차방정식 핵심정리.md").write_text(
            "---\ntitle: 수학 이차방정식 핵심정리\ncategory: 내신\ntags: [내신, 수학]\n---\n\n"
            "> [!ABSTRACT] 수학\n> Quadratic Equations and Discriminant summary.\n",
            encoding="utf-8",
        )

        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "STRATUM_VAULT",
                "STRATUM_APP_DATA_DIR",
                "STRATUM_RECOVERY_DIR",
                "STRATUM_INBOX_DIR",
                "STRATUM_INBOX_INDEX_FILE",
                "STRATUM_PLUGIN_STATE_FILE",
                "STRATUM_CHAT_CONFIG_FILE",
                "STRATUM_USE_RAG",
                "STRATUM_TOKEN",
            )
        }
        os.environ["STRATUM_VAULT"] = str(self.vault)
        os.environ["STRATUM_APP_DATA_DIR"] = str(self.app_data)
        os.environ["STRATUM_RECOVERY_DIR"] = str(self.app_data / "recovery")
        os.environ["STRATUM_INBOX_DIR"] = str(self.inbox)
        os.environ["STRATUM_INBOX_INDEX_FILE"] = str(self.app_data / "inbox-index.json")
        os.environ["STRATUM_PLUGIN_STATE_FILE"] = str(self.app_data / "plugin-state.json")
        os.environ["STRATUM_CHAT_CONFIG_FILE"] = str(self.app_data / "chat-config.json")
        os.environ["STRATUM_USE_RAG"] = "0"
        os.environ["STRATUM_TOKEN"] = ""

        # Force chat CLI unavailable so analysis runs deterministically as structured-draft
        (self.app_data / "chat-config.json").write_text(
            '{"cli_command":"nonexistent_stratum_cli_exam","extra_args":[],"model":""}',
            encoding="utf-8",
        )

        from server import config, main as srv_main
        config.VAULT_ROOT = self.vault.resolve()
        config.APP_DATA_DIR = self.app_data.resolve()
        config.RECOVERY_DIR = (self.app_data / "recovery").resolve()
        config.INBOX_DIR = self.inbox.resolve()
        config.INBOX_INDEX_FILE = (self.app_data / "inbox-index.json").resolve()
        config.PLUGIN_STATE_FILE = (self.app_data / "plugin-state.json").resolve()
        config.CHAT_CONFIG_FILE = (self.app_data / "chat-config.json").resolve()
        config.PLUGINS_DIR = (ROOT_DIR / "plugins").resolve()
        config.USE_REAL_RAG = False
        config.ALLOW_INSECURE_NO_AUTH = True
        config.AUTH_TOKEN = ""
        config.AGENT_TOKEN = ""

        srv_main.vault_service.invalidate_index()
        srv_main.graph_bridge.invalidate()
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
        self.tmp_inbox.cleanup()

    def test_exam_plugin_manifest_valid(self) -> None:
        res = self.client.get("/api/plugins")
        self.assertEqual(res.status_code, 200)
        plugins = {p["id"]: p for p in res.json()["plugins"]}
        self.assertIn("exam-analyzer", plugins)
        self.assertTrue(plugins["exam-analyzer"]["valid"])
        self.assertFalse(plugins["exam-analyzer"]["default_enabled"])
        tog = self.client.post("/api/plugins/exam-analyzer/toggle", json={"enabled": True})
        self.assertEqual(tog.status_code, 200)
        self.assertTrue(tog.json()["plugin"]["enabled"])

    def test_exam_scan_analyze_grayscale_compress_and_approve(self) -> None:
        self.srv_main.plugin_loader.set_enabled("exam-analyzer", True)
        exam_dir = self.inbox / "exam"
        exam_dir.mkdir(parents=True)
        pdf_src = exam_dir / "2026_math_midterm.pdf"
        _create_sample_color_pdf(pdf_src)

        # First scan discovers 1 file; second scan sees 0 new + 1 duplicate
        scan1 = self.client.post("/api/exam/scan")
        self.assertEqual(scan1.status_code, 200)
        self.assertEqual(len(scan1.json()["added"]), 1)
        item_id = scan1.json()["added"][0]["id"]

        scan2 = self.client.post("/api/exam/scan")
        self.assertEqual(scan2.status_code, 200)
        self.assertEqual(len(scan2.json()["added"]), 0)
        self.assertEqual(len(scan2.json()["duplicates"]), 1)

        # Analyze & compress
        an = self.client.post("/api/exam/analyze", json={"item_id": item_id, "dpi": 150, "jpeg_quality": 70})
        self.assertEqual(an.status_code, 200)
        item = an.json()["item"]
        self.assertEqual(item["status"], "review_needed")
        self.assertEqual(item["page_count"], 2)
        self.assertTrue(item["output_note_path"].startswith("내신/"))
        self.assertTrue(item["compressed_pdf_path"].startswith("내신/"))

        # Verify compressed PDF opens cleanly and has 2 pages
        comp_pdf = self.vault / item["compressed_pdf_path"]
        self.assertTrue(comp_pdf.is_file())
        with fitz.open(str(comp_pdf)) as doc:
            self.assertEqual(len(doc), 2)

        # Verify draft analysis markdown structure & wikilink
        note_abs = self.vault / item["output_note_path"]
        self.assertTrue(note_abs.is_file())
        md = note_abs.read_text(encoding="utf-8")
        self.assertIn("status: 확인 필요", md)
        self.assertIn("category: 내신", md)
        self.assertIn("> [!ABSTRACT]", md)
        self.assertIn("Quadratic Equations", md)
        self.assertIn("[[수학 이차방정식 핵심정리]]", md)

        self.assertEqual(self.client.get("/api/status").json()["review_exams"], 1)

        # Approve transitions status to 확정 and clears review_exams count
        app_res = self.client.post("/api/exam/approve", json={"item_id": item_id})
        self.assertEqual(app_res.status_code, 200)
        self.assertEqual(app_res.json()["item"]["status"], "approved")
        self.assertIn("status: 확정", note_abs.read_text(encoding="utf-8"))
        self.assertEqual(self.client.get("/api/status").json()["review_exams"], 0)

    def test_exam_analyze_scan_image_input(self) -> None:
        self.srv_main.plugin_loader.set_enabled("exam-analyzer", True)
        exam_dir = self.inbox / "exam"
        exam_dir.mkdir(parents=True, exist_ok=True)
        img_path = exam_dir / "english_scan.png"
        im = Image.new("RGB", (800, 1100), color=(240, 235, 220))
        im.save(img_path)

        res = self.client.post("/api/exam/analyze", json={"file_path": str(img_path)})
        self.assertEqual(res.status_code, 200)
        item = res.json()["item"]
        self.assertEqual(item["status"], "review_needed")
        self.assertEqual(item["page_count"], 1)

        comp_pdf = self.vault / item["compressed_pdf_path"]
        self.assertTrue(comp_pdf.is_file())
        with fitz.open(str(comp_pdf)) as doc:
            self.assertEqual(len(doc), 1)
        self.assertTrue((self.vault / item["output_note_path"]).is_file())


if __name__ == "__main__":
    unittest.main()
