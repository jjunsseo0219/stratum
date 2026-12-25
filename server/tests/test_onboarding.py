"""Tests for locale-aware welcome note seeding and exact MCP snippet builder."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from server import onboarding


class TestOnboarding(unittest.TestCase):
    def test_detect_system_lang_override(self) -> None:
        self.assertEqual(onboarding.detect_system_lang("ko-KR"), "ko")
        self.assertEqual(onboarding.detect_system_lang("en_US"), "en")

    def test_build_mcp_snippet_uses_absolute_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "my vault"
            vault.mkdir()
            info = onboarding.build_mcp_snippet(vault_root=vault)
            parsed = json.loads(info["json"])
            entry = parsed["mcpServers"]["stratum"]
            self.assertTrue(Path(entry["command"]).is_absolute())
            self.assertTrue(Path(entry["args"][0]).is_absolute())
            self.assertEqual(entry["env"]["STRATUM_VAULT"], str(vault.resolve()))
            self.assertIn("claude mcp add stratum", info["claude_cli"])
            self.assertIn("mcpServers", info["ai_prompt"])

    def test_seed_welcome_note_korean_and_no_respawn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "vault_ko"
            marker = Path(tmp) / "welcome-seeded.json"
            created = onboarding.seed_welcome_note_if_empty(
                vault_root=vault, marker_file=marker, lang="ko"
            )
            self.assertEqual(created, "00_시작하기 (Stratum 설정 가이드).md")
            note_path = vault / created
            self.assertTrue(note_path.exists())
            text = note_path.read_text(encoding="utf-8")
            self.assertIn("Stratum에 오신 것을 환영합니다", text)
            self.assertIn("mcpServers", text)
            self.assertIn(str(vault.resolve()), text)

            # Deleting the note must not trigger regeneration
            note_path.unlink()
            again = onboarding.seed_welcome_note_if_empty(
                vault_root=vault, marker_file=marker, lang="ko"
            )
            self.assertIsNone(again)
            self.assertFalse(note_path.exists())

    def test_seed_welcome_note_english(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "vault_en"
            marker = Path(tmp) / "welcome-seeded.json"
            created = onboarding.seed_welcome_note_if_empty(
                vault_root=vault, marker_file=marker, lang="en"
            )
            self.assertEqual(created, "00_Getting_Started (Stratum Setup Guide).md")
            text = (vault / created).read_text(encoding="utf-8")
            self.assertIn("Welcome to Stratum", text)
            self.assertIn("claude mcp add stratum", text)

    def test_seed_skips_existing_non_empty_vault(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "existing"
            vault.mkdir()
            (vault / "Existing.md").write_text("# Already here\n", encoding="utf-8")
            marker = Path(tmp) / "welcome-seeded.json"
            created = onboarding.seed_welcome_note_if_empty(
                vault_root=vault, marker_file=marker, lang="ko"
            )
            self.assertIsNone(created)
            self.assertEqual(list(vault.glob("*.md")), [vault / "Existing.md"])


if __name__ == "__main__":
    unittest.main()
