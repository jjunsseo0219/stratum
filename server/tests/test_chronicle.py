"""Isolated tests for Decision & Interest Chronicle (ChronicleService + API endpoints)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _init_chronicle_vault(vault: Path) -> None:
    (vault / "프로젝트").mkdir(parents=True)
    (vault / "내신").mkdir(parents=True)
    (vault / "인사이트").mkdir(parents=True)
    (vault / "past").mkdir(parents=True)

    proj_note = vault / "프로젝트" / "Stratum_로드맵.md"
    proj_note.write_text(
        '---\ntitle: "Stratum 로드맵"\ncategory: "프로젝트"\ntags: ["Stratum", "AI"]\ncreated: "2026-10-05"\n---\n\n'
        "> [!ABSTRACT]\n> 초기 로드맵\n\n"
        "## 📝 변경 이력\n"
        "- **2026-10-05**: 최초 초안 작성.\n"
        "- **2026-12-10 (개정 1)**: 무관리 자동화 방향 확정.\n",
        encoding="utf-8",
    )

    # _LOG.md with both upgrade (decision) and lint entries
    (vault / "_LOG.md").write_text(
        '---\ntitle: "LOG"\n---\n\n'
        "## [2026-11-02 10:00] lint | 정기 건강검진\n"
        "- **상세**: 깨진 링크 0건\n\n"
        "## [2026-11-20 15:30] upgrade | 검색 엔진 RRF v4 적용\n"
        "- **상세**: 그래프 부스팅 결합\n",
        encoding="utf-8",
    )

    # past/ snapshot with archive_reason + sensitive file that must be ignored
    (vault / "past" / "2026-10-18_구버전_로드맵.md").write_text(
        '---\ntitle: "구버전 로드맵"\ncategory: "프로젝트"\narchived_at: "2026-10-18 09:00"\narchive_reason: "단일 MCP 구조로 전환"\n---\n\n'
        "과거 본문\n",
        encoding="utf-8",
    )
    (vault / "past" / "2026-11-01_password_backup.md").write_text("secret\n", encoding="utf-8")

    # Initialize git repo with commits across 3 months
    subprocess.run(["git", "init"], cwd=str(vault), capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(vault), capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(vault), capture_output=True)
    subprocess.run(["git", "add", "."], cwd=str(vault), capture_output=True)
    env_oct = {**os.environ, "GIT_AUTHOR_DATE": "2026-10-05T10:00:00+09:00", "GIT_COMMITTER_DATE": "2026-10-05T10:00:00+09:00"}
    subprocess.run(["git", "commit", "-m", "initial roadmap"], cwd=str(vault), env=env_oct, capture_output=True)

    # Separate git-only commit date on 2026-11-12
    proj_note.write_text(proj_note.read_text(encoding="utf-8") + "\n11월 커밋\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(vault), capture_output=True)
    env_nov = {**os.environ, "GIT_AUTHOR_DATE": "2026-11-12T12:00:00+09:00", "GIT_COMMITTER_DATE": "2026-11-12T12:00:00+09:00"}
    subprocess.run(["git", "commit", "-m", "november architecture tweak"], cwd=str(vault), env=env_nov, capture_output=True)

    # Same day as changelog -> should be deduped against changelog on 2026-12-10
    proj_note.write_text(proj_note.read_text(encoding="utf-8") + "\n추가 본문\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(vault), capture_output=True)
    env_dec = {**os.environ, "GIT_AUTHOR_DATE": "2026-12-10T11:00:00+09:00", "GIT_COMMITTER_DATE": "2026-12-10T11:00:00+09:00"}
    subprocess.run(["git", "commit", "-m", "dec update"], cwd=str(vault), env=env_dec, capture_output=True)

    # Create study note in December so its commit and changelog both sit in 2026-12-15 (deduped)
    study_note = vault / "내신" / "수학_기말_정리.md"
    study_note.write_text(
        '---\ntitle: "수학 기말 정리"\ncategory: "내신"\ntags: ["수학", "기말"]\ncreated: "2026-12-15"\n---\n\n'
        "> [!ABSTRACT]\n> 수학 핵심 정리\n\n"
        "## 📝 변경 이력\n"
        "- **2026-12-15**: 서술형 함정 패턴 추가.\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=str(vault), capture_output=True)
    env_dec2 = {**os.environ, "GIT_AUTHOR_DATE": "2026-12-15T14:00:00+09:00", "GIT_COMMITTER_DATE": "2026-12-15T14:00:00+09:00"}
    subprocess.run(["git", "commit", "-m", "add math study note"], cwd=str(vault), env=env_dec2, capture_output=True)


class TestChronicleService(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_vault = tempfile.TemporaryDirectory()
        self.tmp_app_data = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp_vault.name)
        self.app_data = Path(self.tmp_app_data.name)
        _init_chronicle_vault(self.vault)

        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "STRATUM_VAULT",
                "STRATUM_APP_DATA_DIR",
                "STRATUM_RECOVERY_DIR",
                "STRATUM_PROPOSALS_DIR",
                "STRATUM_USE_RAG",
                "STRATUM_TOKEN",
            )
        }
        os.environ["STRATUM_VAULT"] = str(self.vault)
        os.environ["STRATUM_APP_DATA_DIR"] = str(self.app_data)
        os.environ["STRATUM_RECOVERY_DIR"] = str(self.app_data / "recovery")
        os.environ["STRATUM_PROPOSALS_DIR"] = str(self.app_data / "proposals")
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
            "USE_REAL_RAG": config.USE_REAL_RAG,
            "AUTH_TOKEN": config.AUTH_TOKEN,
        }
        config.VAULT_ROOT = self.vault.resolve()
        config.APP_DATA_DIR = self.app_data.resolve()
        config.RECOVERY_DIR = (self.app_data / "recovery").resolve()
        config.PROPOSALS_DIR = (self.app_data / "proposals").resolve()
        config.USE_REAL_RAG = False
        config.ALLOW_INSECURE_NO_AUTH = True
        config.AUTH_TOKEN = ""
        config.AGENT_TOKEN = ""

        srv_main.vault_service.invalidate_index()
        srv_main.graph_bridge.invalidate()
        self.client = TestClient(srv_main.app)

    def tearDown(self) -> None:
        for attr, val in self._orig_cfg.items():
            setattr(self._config, attr, val)
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp_vault.cleanup()
        self.tmp_app_data.cleanup()

    def test_chronicle_aggregates_all_four_sources_and_filters(self) -> None:
        res = self.client.get("/api/chronicle?period=all")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        s = data["summary"]
        self.assertEqual(s["changelog_count"], 3)
        self.assertEqual(s["wiki_log_count"], 1)
        self.assertEqual(s["lint_skipped"], 1)
        self.assertEqual(s["past_snapshot_count"], 1)  # password_backup excluded
        self.assertGreaterEqual(s["git_event_count"], 1)

        # Dedup check: no git_timeline event duplicates changelog on 2026-12-10
        dup_dec = [
            ev
            for ev in data["events"]
            if ev["source"] == "git_timeline" and ev["date"] == "2026-12-10" and ev["path"] == "프로젝트/Stratum_로드맵.md"
        ]
        self.assertEqual(len(dup_dec), 0)

        # include_lint=1 adds the lint entry
        with_lint = self.client.get("/api/chronicle?period=all&include_lint=1").json()
        self.assertEqual(with_lint["summary"]["wiki_log_count"], 2)
        self.assertEqual(with_lint["summary"]["lint_skipped"], 0)

        # Category filter & explicit quarter period
        q4 = self.client.get("/api/chronicle?period=2026-Q4&category=내신").json()
        self.assertEqual(q4["summary"]["period_label"], "2026-Q4")
        self.assertEqual(q4["summary"]["total_events"], 1)
        self.assertEqual(q4["events"][0]["title"], "수학 기말 정리")

        # Sensitive file never appears
        self.assertFalse(any("password_backup" in ev["path"] for ev in data["events"]))

    def test_monthly_trends_interest_shifts_and_top_evolved(self) -> None:
        data = self.client.get("/api/chronicle?period=all").json()
        months = [m["month"] for m in data["monthly_trends"]]
        self.assertIn("2026-10", months)
        self.assertIn("2026-11", months)
        self.assertIn("2026-12", months)

        shifts = data["interest_shifts"]
        self.assertTrue(shifts["compared"])
        rising_cats = [c["category"] for c in shifts["rising_categories"]]
        self.assertIn("내신", rising_cats)

        top = data["top_evolved_notes"]
        self.assertGreaterEqual(len(top), 2)
        self.assertEqual(top[0]["path"], "프로젝트/Stratum_로드맵.md")
        self.assertGreaterEqual(top[0]["revision_count"], 3)

    def test_retrospective_generation_and_save_to_vault(self) -> None:
        # Preview without saving
        prev = self.client.post(
            "/api/chronicle/retrospective",
            json={"period": "2026-Q4", "save_to_vault": False},
        )
        self.assertEqual(prev.status_code, 200)
        p_data = prev.json()
        self.assertFalse(p_data["saved"])
        self.assertIn("> [!ABSTRACT]", p_data["markdown"])
        self.assertIn("[[Stratum_로드맵]]", p_data["markdown"])
        self.assertIn("## 📝 변경 이력", p_data["markdown"])
        self.assertFalse((self.vault / p_data["suggested_path"]).exists())

        # Save to vault
        saved = self.client.post(
            "/api/chronicle/retrospective",
            json={"period": "2026-Q4", "save_to_vault": True},
        )
        self.assertEqual(saved.status_code, 200)
        s_data = saved.json()
        self.assertTrue(s_data["saved"])
        saved_file = self.vault / s_data["saved_path"]
        self.assertTrue(saved_file.is_file())
        self.assertIn("[연대기] 2026-Q4", saved_file.read_text(encoding="utf-8"))

        # Reject sensitive & traversal paths
        self.assertEqual(
            self.client.post(
                "/api/chronicle/retrospective",
                json={"period": "2026-Q4", "save_to_vault": True, "target_path": "인사이트/secret_log.md"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/api/chronicle/retrospective",
                json={"period": "2026-Q4", "save_to_vault": True, "target_path": "../../evil.md"},
            ).status_code,
            400,
        )


if __name__ == "__main__":
    unittest.main()
