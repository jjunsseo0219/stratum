"""Unit tests for public release hygiene: .env loader, OS portability, and handoff defaults."""

from __future__ import annotations

import ast
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mcp_server import stratum_bridge
from server import config, proposals


class PublicHygieneTests(unittest.TestCase):
    def _save_env(self, keys: list[str]) -> dict[str, str | None]:
        return {k: os.environ.get(k) for k in keys}

    def _restore_env(self, saved: dict[str, str | None]) -> None:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_dotenv_loader_syntax_precedence_and_disable(self) -> None:
        keys = [
            "STRATUM_DISABLE_DOTENV",
            "TEST_HYGIENE_PLAIN",
            "TEST_HYGIENE_EXPORTED",
            "TEST_HYGIENE_DQUOTED",
            "TEST_HYGIENE_SQUOTED",
            "TEST_HYGIENE_INLINE",
            "TEST_HYGIENE_EXISTING",
        ]
        saved = self._save_env(keys)
        try:
            for k in keys:
                os.environ.pop(k, None)
            os.environ["TEST_HYGIENE_EXISTING"] = "from-os"

            with tempfile.TemporaryDirectory() as tmp:
                env_file = Path(tmp) / ".env"
                env_file.write_text(
                    "\n".join(
                        [
                            "# Full-line comment",
                            "   ",
                            "TEST_HYGIENE_PLAIN = hello",
                            "export TEST_HYGIENE_EXPORTED=exported-val",
                            'TEST_HYGIENE_DQUOTED="double quoted # kept"',
                            "TEST_HYGIENE_SQUOTED='single quoted # kept'",
                            "TEST_HYGIENE_INLINE=trimmed-val   # inline comment",
                            "TEST_HYGIENE_EXISTING=from-file",
                            "MALFORMED_LINE_WITHOUT_EQUALS",
                        ]
                    ),
                    encoding="utf-8",
                )

                # Test both server.config and mcp_server.stratum_bridge loaders
                for loader in (config._load_dotenv, stratum_bridge._load_dotenv):
                    for k in keys[1:]:
                        if k == "TEST_HYGIENE_EXISTING":
                            os.environ[k] = "from-os"
                        else:
                            os.environ.pop(k, None)
                    loader(env_file)
                    self.assertEqual(os.environ.get("TEST_HYGIENE_PLAIN"), "hello")
                    self.assertEqual(os.environ.get("TEST_HYGIENE_EXPORTED"), "exported-val")
                    self.assertEqual(os.environ.get("TEST_HYGIENE_DQUOTED"), "double quoted # kept")
                    self.assertEqual(os.environ.get("TEST_HYGIENE_SQUOTED"), "single quoted # kept")
                    self.assertEqual(os.environ.get("TEST_HYGIENE_INLINE"), "trimmed-val")
                    self.assertEqual(os.environ.get("TEST_HYGIENE_EXISTING"), "from-os")

                # Disabled mode skips loading entirely
                os.environ.pop("TEST_HYGIENE_PLAIN", None)
                os.environ["STRATUM_DISABLE_DOTENV"] = "1"
                config._load_dotenv(env_file)
                stratum_bridge._load_dotenv(env_file)
                self.assertNotIn("TEST_HYGIENE_PLAIN", os.environ)
        finally:
            self._restore_env(saved)

    def test_get_app_data_dir_cross_platform(self) -> None:
        keys = ["STRATUM_APP_DATA_DIR", "LOCALAPPDATA", "XDG_DATA_HOME"]
        saved = self._save_env(keys)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                override = base / "custom-data"
                win_local = base / "win-local"
                xdg_home = base / "xdg-home"
                expected_override = override.resolve()
                expected_win = (win_local / "stratum").resolve()
                expected_xdg = (xdg_home / "stratum").resolve()
                expected_posix_default = (Path.home() / ".local" / "share" / "stratum").resolve()

                for mod in (config, stratum_bridge):
                    # 1. Explicit STRATUM_APP_DATA_DIR always wins
                    os.environ["STRATUM_APP_DATA_DIR"] = str(override)
                    self.assertEqual(mod.get_app_data_dir(), expected_override)

                    # 2. Windows uses LOCALAPPDATA/stratum
                    os.environ.pop("STRATUM_APP_DATA_DIR", None)
                    os.environ["LOCALAPPDATA"] = str(win_local)
                    with mock.patch.object(mod, "_is_windows", return_value=True):
                        self.assertEqual(mod.get_app_data_dir(), expected_win)

                    # 3. POSIX uses XDG_DATA_HOME/stratum when set
                    os.environ["XDG_DATA_HOME"] = str(xdg_home)
                    with mock.patch.object(mod, "_is_windows", return_value=False):
                        self.assertEqual(mod.get_app_data_dir(), expected_xdg)

                    # 4. POSIX falls back to ~/.local/share/stratum
                    os.environ.pop("XDG_DATA_HOME", None)
                    with mock.patch.object(mod, "_is_windows", return_value=False):
                        self.assertEqual(mod.get_app_data_dir(), expected_posix_default)
        finally:
            self._restore_env(saved)

    def test_mirror_proposal_backup_on_posix_without_drive(self) -> None:
        saved_env = os.environ.get("STRATUM_PROPOSALS_BACKUP_DIR")
        saved_cfg_dir = config.PROPOSALS_BACKUP_DIR
        try:
            os.environ.pop("STRATUM_PROPOSALS_BACKUP_DIR", None)
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                src_fp = tmp_path / "prop_test_01.json"
                raw = '{"id": "prop_test_01"}'
                src_fp.write_text(raw, encoding="utf-8")

                # Simulate a POSIX Path with drive == ""
                class _NoDrivePath:
                    def __init__(self, inner: Path) -> None:
                        self._inner = inner
                        self.drive = ""

                    def mkdir(self, *args: object, **kwargs: object) -> None:
                        self._inner.mkdir(*args, **kwargs)  # type: ignore[arg-type]

                    def __truediv__(self, other: str) -> Path:
                        return self._inner / other

                # server.proposals
                b1 = tmp_path / "backup_srv"
                config.PROPOSALS_BACKUP_DIR = _NoDrivePath(b1)  # type: ignore[assignment]
                with mock.patch.object(proposals, "_is_windows", return_value=False):
                    proposals._mirror_proposal_backup(src_fp, raw)
                self.assertEqual((b1 / src_fp.name).read_text(encoding="utf-8"), raw)

                # mcp_server.stratum_bridge
                b2 = tmp_path / "backup_mcp"
                with (
                    mock.patch.object(stratum_bridge, "_is_windows", return_value=False),
                    mock.patch.object(stratum_bridge, "get_proposals_backup_dir", return_value=_NoDrivePath(b2)),
                ):
                    stratum_bridge._mirror_proposal_backup(src_fp, raw)
                self.assertEqual((b2 / src_fp.name).read_text(encoding="utf-8"), raw)
        finally:
            config.PROPOSALS_BACKUP_DIR = saved_cfg_dir
            if saved_env is None:
                os.environ.pop("STRATUM_PROPOSALS_BACKUP_DIR", None)
            else:
                os.environ["STRATUM_PROPOSALS_BACKUP_DIR"] = saved_env

    def test_handoff_area_normalization(self) -> None:
        self.assertIn("문서·위키", stratum_bridge.HANDOFF_AREAS)
        self.assertEqual(stratum_bridge._normalize_area(""), "문서·위키")
        self.assertEqual(stratum_bridge._normalize_area("커스텀 영역"), "커스텀 영역")
        self.assertEqual(len(stratum_bridge._normalize_area("a" * 60)), 40)

    def test_readme_mcp_core_tools_match_server(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        server_py = repo_root / "mcp_server" / "server.py"
        tree = ast.parse(server_py.read_text(encoding="utf-8"), filename=str(server_py))

        discovered: set[str] = set()
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and isinstance(dec.func.value, ast.Name)
                    and dec.func.value.id == "server"
                    and dec.func.attr == "tool"
                ):
                    discovered.add(node.name)

        expected = {
            "search_wiki",
            "read_wiki_note",
            "open_note",
            "propose_edit",
            "list_pending_reviews",
            "inbox_submit",
            "automation_status",
            "automation_run_now",
            "vault_lint",
            "vault_chronicle",
            "generate_chronicle_report",
        }
        self.assertEqual(discovered, expected)
        self.assertEqual(len(discovered), 11)

        readme_ko = (repo_root / "README.md").read_text(encoding="utf-8")
        readme_en = (repo_root / "README.en.md").read_text(encoding="utf-8")

        for name in expected:
            self.assertIn(f"`{name}`", readme_ko, f"README.md missing MCP tool `{name}`")
            self.assertIn(f"`{name}`", readme_en, f"README.en.md missing MCP tool `{name}`")

        self.assertNotIn("16개 핵심 도구", readme_ko)
        self.assertNotIn("16 built-in tools", readme_en)
        self.assertIn("11개", readme_ko)
        self.assertIn("11 built-in core tools", readme_en)


if __name__ == "__main__":
    unittest.main()
