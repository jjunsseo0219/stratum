"""Tests for mcp_server/server.py tool signatures (VERIFY-02) and security guards (SEC-003, 006, 007)."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
MCP_DIR = ROOT_DIR / "mcp_server"


def _load_mcp_server():
    orig_sys_path = list(sys.path)
    try:
        spec = importlib.util.spec_from_file_location("stratum_mcp_server_isolated", str(MCP_DIR / "server.py"))
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path[:] = orig_sys_path


mcp_srv = _load_mcp_server()


class TestMcpServerSignaturesAndSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_vault = tempfile.TemporaryDirectory()
        self.tmp_app = tempfile.TemporaryDirectory()
        self.tmp_inbox = tempfile.TemporaryDirectory()
        self.tmp_handoff = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp_vault.name)
        self.app_data = Path(self.tmp_app.name)
        self.inbox = Path(self.tmp_inbox.name)
        self.handoff = Path(self.tmp_handoff.name)

        self._orig_env = {
            k: os.environ.get(k)
            for k in ("STRATUM_VAULT", "STRATUM_APP_DATA_DIR", "STRATUM_INBOX_DIR", "STRATUM_HANDOFF_DIR")
        }
        os.environ["STRATUM_VAULT"] = str(self.vault)
        os.environ["STRATUM_APP_DATA_DIR"] = str(self.app_data)
        os.environ["STRATUM_INBOX_DIR"] = str(self.inbox)
        os.environ["STRATUM_HANDOFF_DIR"] = str(self.handoff)

        (self.vault / "프로젝트").mkdir(parents=True)
        (self.vault / "프로젝트" / "Note.md").write_text("# Hello\nkeyword\n", encoding="utf-8")
        (self.vault / "프로젝트" / "password_file.md").write_text("secret", encoding="utf-8")
        (self.vault / ".git").mkdir(parents=True)
        (self.vault / ".git" / "config").write_text("[core]\n", encoding="utf-8")
        (self.vault / "프로젝트" / "raw.txt").write_text("not markdown", encoding="utf-8")

    def tearDown(self) -> None:
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp_vault.cleanup()
        self.tmp_app.cleanup()
        self.tmp_inbox.cleanup()
        self.tmp_handoff.cleanup()

    def test_all_16_mcp_tools_callable_without_signature_drift(self) -> None:
        self.assertTrue(json.loads(mcp_srv.search_wiki("keyword"))["ok"])
        self.assertTrue(json.loads(mcp_srv.read_wiki_note("프로젝트/Note.md"))["ok"])
        self.assertTrue(json.loads(mcp_srv.open_note("프로젝트/Note.md"))["ok"])
        self.assertTrue(json.loads(mcp_srv.propose_edit("프로젝트/Note.md", "# Updated\n", reason="test"))["ok"])
        self.assertTrue(json.loads(mcp_srv.list_pending_reviews())["ok"])

        off_dir = self.inbox / "office"
        ex_dir = self.inbox / "exam"
        off_dir.mkdir(parents=True, exist_ok=True)
        ex_dir.mkdir(parents=True, exist_ok=True)
        csv_fp = off_dir / "t.csv"
        csv_fp.write_text("a,b\n1,2\n", encoding="utf-8")
        pdf_fp = ex_dir / "e.pdf"
        pdf_fp.write_bytes(b"%PDF-1.4\ntest\n")

        self.assertTrue(json.loads(mcp_srv.inbox_submit(str(csv_fp), plugin="office-converter"))["ok"])
        self.assertTrue(json.loads(mcp_srv.automation_status(limit=5))["ok"])
        # Offline mode returns ok=False cleanly (no TypeError)
        self.assertEqual(json.loads(mcp_srv.automation_run_now(force_immediate=True))["mode"], "offline")

        created = json.loads(mcp_srv.handoff_create(title="Card 1", source="gemini"))
        self.assertTrue(created["ok"])
        cid = created["card"]["id"]
        self.assertTrue(json.loads(mcp_srv.handoff_update(card_id=cid, title="Card 1 Renamed", status="확인 필요"))["ok"])
        self.assertEqual(json.loads(mcp_srv.handoff_list(status="확인 필요"))["count"], 1)

        self.assertTrue(json.loads(mcp_srv.exam_analyze(file_path=str(pdf_fp)))["ok"])
        self.assertTrue(json.loads(mcp_srv.office_convert(file_path=str(csv_fp), category="프로젝트"))["ok"])
        self.assertEqual(json.loads(mcp_srv.vault_lint())["mode"], "offline")
        self.assertTrue(json.loads(mcp_srv.vault_chronicle(period="all"))["ok"])

        rep = json.loads(mcp_srv.generate_chronicle_report(period="all", save_to_vault=True))
        self.assertTrue(rep["ok"])
        self.assertFalse(rep["saved"])
        self.assertTrue(rep["proposed"])

    def test_read_wiki_note_blocks_hidden_sensitive_and_non_md(self) -> None:
        self.assertFalse(json.loads(mcp_srv.read_wiki_note(".git/config"))["ok"])
        self.assertFalse(json.loads(mcp_srv.read_wiki_note("프로젝트/password_file.md"))["ok"])
        self.assertFalse(json.loads(mcp_srv.read_wiki_note("프로젝트/raw.txt"))["ok"])


if __name__ == "__main__":
    unittest.main()
