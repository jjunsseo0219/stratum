"""Isolated integration tests for Stratum Python bridge (never touches a real vault)."""

from __future__ import annotations

import json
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


def _init_mock_vault(vault_dir: Path) -> None:
    obs = vault_dir / ".obsidian"
    (obs / "snippets").mkdir(parents=True, exist_ok=True)
    (obs / "app.json").write_text(
        json.dumps({"showInlineTitle": True, "readableLineLength": True, "alwaysUpdateLinks": True}),
        encoding="utf-8",
    )
    (obs / "appearance.json").write_text(
        json.dumps({"theme": "obsidian", "enabledCssSnippets": ["hide-subnotes"]}),
        encoding="utf-8",
    )
    (obs / "graph.json").write_text(
        json.dumps({"showTags": True, "showOrphans": True, "hideUnresolved": True, "repelStrength": 12}),
        encoding="utf-8",
    )
    (obs / "snippets" / "hide-subnotes.css").write_text("/* hide _sub */", encoding="utf-8")

    (vault_dir / "프로젝트").mkdir(parents=True)
    (vault_dir / "내신").mkdir(parents=True)
    (vault_dir / "내신" / "math_sub").mkdir(parents=True)

    (vault_dir / "프로젝트" / "Alpha Note.md").write_text(
        '---\ntitle: "Alpha Note"\ncategory: "프로젝트"\ntags: ["ai", "rag"]\ncreated: "2026-11-01"\n---\n\n'
        "> [!ABSTRACT] 핵심 요약\n> 알파 테스트 노트입니다.\n\n"
        "# 개요\nBeta Note 문서와 연결됩니다: [[Beta Note|베타 별칭]] 및 [[Beta Note#세부]].\n"
        "코드블록 안의 [[Beta Note]]는 변경되면 안 됩니다.\n\n"
        "```md\n[[Beta Note]]\n```\n\n"
        "깨진 링크: [[Missing Target]]\n",
        encoding="utf-8",
    )
    (vault_dir / "내신" / "Beta Note.md").write_text(
        '---\ntitle: "Beta Note"\ncategory: "내신"\ntags: ["rag", "math"]\ncreated: "2026-11-10"\n---\n\n'
        "> [!ABSTRACT] 핵심 요약\n> 베타 테스트 노트입니다.\n\n"
        "# 세부\nAlpha Note를 참조합니다: [[Alpha Note]].\n",
        encoding="utf-8",
    )
    (vault_dir / "프로젝트" / "Orphan Draft.md").write_text(
        "프론트매터와 링크가 없는 고아 노트입니다. Alpha Note 키워드를 언급합니다.\n",
        encoding="utf-8",
    )
    (vault_dir / "내신" / "math_sub" / "Hidden Sub.md").write_text("# Hidden\n", encoding="utf-8")
    (vault_dir / "내신" / "exam.pdf").write_bytes(b"%PDF-1.4\n%test pdf bytes\n")

    # Initialize git repository with 2 commits for Y-axis time threads
    subprocess.run(["git", "init"], cwd=str(vault_dir), capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(vault_dir), capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(vault_dir), capture_output=True)
    subprocess.run(["git", "add", "."], cwd=str(vault_dir), capture_output=True)
    env1 = {**os.environ, "GIT_AUTHOR_DATE": "2026-11-01T10:00:00+09:00", "GIT_COMMITTER_DATE": "2026-11-01T10:00:00+09:00"}
    subprocess.run(["git", "commit", "-m", "initial commit"], cwd=str(vault_dir), env=env1, capture_output=True)

    alpha = vault_dir / "프로젝트" / "Alpha Note.md"
    alpha.write_text(alpha.read_text(encoding="utf-8") + "\n추가 수정 내용.\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(vault_dir), capture_output=True)
    env2 = {**os.environ, "GIT_AUTHOR_DATE": "2026-12-01T10:00:00+09:00", "GIT_COMMITTER_DATE": "2026-12-01T10:00:00+09:00"}
    subprocess.run(["git", "commit", "-m", "update alpha"], cwd=str(vault_dir), env=env2, capture_output=True)


class TestStratumAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_app_data = tempfile.TemporaryDirectory()
        self.tmp_plugins = tempfile.TemporaryDirectory()
        self.tmp_inbox = tempfile.TemporaryDirectory()
        self.vault_path = Path(self.tmp.name)
        self.app_data_path = Path(self.tmp_app_data.name)
        self.plugins_path = Path(self.tmp_plugins.name)
        self.inbox_path = Path(self.tmp_inbox.name)
        _init_mock_vault(self.vault_path)

        os.environ["STRATUM_VAULT"] = str(self.vault_path)
        os.environ["STRATUM_APP_DATA_DIR"] = str(self.app_data_path)
        os.environ["STRATUM_RECOVERY_DIR"] = str(self.app_data_path / "recovery")
        os.environ["STRATUM_PROPOSALS_DIR"] = str(self.app_data_path / "proposals")
        os.environ["STRATUM_PLUGIN_STATE_FILE"] = str(self.app_data_path / "plugin-state.json")
        os.environ["STRATUM_PLUGINS_DIR"] = str(self.plugins_path)
        os.environ["STRATUM_USER_PLUGINS_DIR"] = str(self.app_data_path / "plugins")
        os.environ["STRATUM_INBOX_DIR"] = str(self.inbox_path)
        os.environ["STRATUM_INBOX_INDEX_FILE"] = str(self.app_data_path / "inbox-index.json")
        os.environ["STRATUM_AUTOMATION_CONFIG_FILE"] = str(self.app_data_path / "automation-config.json")
        os.environ["STRATUM_AUTOMATION_LOG_FILE"] = str(self.app_data_path / "automation-log.jsonl")
        os.environ["STRATUM_USE_RAG"] = "0"
        os.environ["STRATUM_TOKEN"] = ""

        # Re-point server config module dynamically for clean isolation
        from server import config, main as srv_main
        config.VAULT_ROOT = self.vault_path.resolve()
        config.APP_DATA_DIR = self.app_data_path.resolve()
        config.RECOVERY_DIR = (self.app_data_path / "recovery").resolve()
        config.PROPOSALS_DIR = (self.app_data_path / "proposals").resolve()
        config.PLUGIN_STATE_FILE = (self.app_data_path / "plugin-state.json").resolve()
        config.PLUGINS_DIR = self.plugins_path.resolve()
        config.USER_PLUGINS_DIR = (self.app_data_path / "plugins").resolve()
        config.INBOX_DIR = self.inbox_path.resolve()
        config.INBOX_INDEX_FILE = (self.app_data_path / "inbox-index.json").resolve()
        config.AUTOMATION_CONFIG_FILE = (self.app_data_path / "automation-config.json").resolve()
        config.AUTOMATION_LOG_FILE = (self.app_data_path / "automation-log.jsonl").resolve()
        config.SEARCH_INDEX_FILE = (self.app_data_path / "cache" / "vault_index.sqlite").resolve()
        config.SEARCH_CONFIG_FILE = (self.app_data_path / "search-config.json").resolve()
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
        self.tmp.cleanup()
        self.tmp_app_data.cleanup()
        self.tmp_plugins.cleanup()
        self.tmp_inbox.cleanup()

    def test_health_and_obsidian_config(self) -> None:
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "ok")

        cfg = self.client.get("/api/config").json()
        self.assertEqual(cfg["theme"], "dark")
        self.assertTrue(cfg["hideSubFolders"])
        self.assertEqual(cfg["graph"]["repelStrength"], 12.0)

    def test_vault_tree_hides_sub_folders_and_includes_pdf(self) -> None:
        data = self.client.get("/api/vault/tree").json()
        paths = [f["path"] for f in data["files"]]
        self.assertIn("프로젝트/Alpha Note.md", paths)
        self.assertIn("내신/Beta Note.md", paths)
        self.assertIn("내신/exam.pdf", paths)
        self.assertFalse(any("math_sub" in p for p in paths))

    def test_path_traversal_rejected(self) -> None:
        r = self.client.get("/api/notes/read?path=../../Windows/System32/drivers/etc/hosts")
        self.assertEqual(r.status_code, 400)

    def test_read_note_metadata_backlinks_and_raw_pdf(self) -> None:
        data = self.client.get("/api/notes/read?path=내신/Beta Note.md").json()
        self.assertEqual(data["title"], "Beta Note")
        self.assertEqual(data["category"], "내신")
        self.assertIn("rag", data["tags"])
        self.assertTrue(any(b["source_path"] == "프로젝트/Alpha Note.md" for b in data["backlinks"]))
        self.assertEqual(data["headings"][0]["text"], "세부")

        pdf_resp = self.client.get("/api/files/raw?path=내신/exam.pdf")
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp.headers["content-type"], "application/pdf")

    def test_save_recovery_snapshot_and_restore(self) -> None:
        orig = self.client.get("/api/notes/read?path=프로젝트/Alpha Note.md").json()["content"]
        self.client.post("/api/notes/save", json={"path": "프로젝트/Alpha Note.md", "content": orig + "\nNEW_LINE"})
        snaps = self.client.get("/api/recovery/list?path=프로젝트/Alpha Note.md").json()["snapshots"]
        self.assertGreaterEqual(len(snaps), 1)
        snap_id = snaps[0]["id"]
        self.client.post("/api/recovery/restore", json={"path": "프로젝트/Alpha Note.md", "id": snap_id})
        restored = self.client.get("/api/notes/read?path=프로젝트/Alpha Note.md").json()["content"]
        self.assertNotIn("NEW_LINE", restored)

    def test_rename_updates_wikilinks_preserving_aliases_headings_and_fences(self) -> None:
        res = self.client.post(
            "/api/entries/rename",
            json={"old_path": "내신/Beta Note.md", "new_path": "내신/Gamma Note.md", "update_links": True},
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertIn("프로젝트/Alpha Note.md", body["updated_links_files"])

        alpha_text = self.client.get("/api/notes/read?path=프로젝트/Alpha Note.md").json()["content"]
        self.assertIn("[[Gamma Note|베타 별칭]]", alpha_text)
        self.assertIn("[[Gamma Note#세부]]", alpha_text)
        # Inside fenced code block, original link stays untouched
        self.assertIn("```md\n[[Beta Note]]\n```", alpha_text)

    def test_archive_to_past_and_lint_and_suggestions(self) -> None:
        arch = self.client.post(
            "/api/notes/archive",
            json={"path": "프로젝트/Alpha Note.md", "reason": "test snapshot", "mode": "snapshot"},
        ).json()
        self.assertTrue(arch["ok"])
        self.assertTrue(arch["archive_path"].startswith("past/"))

        lint = self.client.get("/api/lint").json()
        self.assertEqual(lint["summary"]["broken_count"], 1)
        self.assertEqual(lint["summary"]["orphan_count"], 1)
        self.assertEqual(lint["summary"]["schema_count"], 1)

        sugg = self.client.post(
            "/api/notes/suggest-links",
            json={"path": "프로젝트/Orphan Draft.md", "text": "Alpha Note 키워드 언급"},
        ).json()["suggestions"]
        self.assertTrue(any(s["stem"] == "Alpha Note" for s in sugg))

    def test_unified_3d_graph_and_local_graph(self) -> None:
        g = self.client.get("/api/graph/3d?rebuild=1").json()
        self.assertEqual(g["total_docs"], 3)
        self.assertGreaterEqual(g["total_versions"], 4)  # Alpha has 2 git commits
        self.assertGreaterEqual(g["total_doc_links"], 1)
        self.assertGreaterEqual(len(g["thread_edges"]), 1)
        self.assertGreaterEqual(len(g["tag_nodes"]), 1)
        self.assertEqual(len(g["unresolved_nodes"]), 1)

        lg = self.client.get("/api/graph/local?path=프로젝트/Alpha Note.md&depth=2").json()
        node_ids = {n["id"] for n in lg["nodes"]}
        self.assertIn("프로젝트/Alpha Note.md", node_ids)
        self.assertIn("내신/Beta Note.md", node_ids)

    def test_text_search_and_tags_and_properties_and_git_status(self) -> None:
        sr = self.client.get("/api/search?q=베타&mode=text").json()
        self.assertGreaterEqual(len(sr["results"]), 1)

        tags = self.client.get("/api/tags").json()["tags"]
        self.assertTrue(any(t["tag"] == "rag" and t["count"] == 2 for t in tags))

        props = self.client.get("/api/properties").json()["properties"]
        self.assertTrue(any(p["key"] == "category" for p in props))

        gs = self.client.get("/api/git/status").json()
        self.assertTrue(gs["is_repo"])

    def test_unquoted_yaml_date_and_datetime_serialize_cleanly(self) -> None:
        self.client.post(
            "/api/notes/create",
            json={
                "path": "학생자치/date_test.md",
                "content": (
                    "---\n"
                    "title: Date Test\n"
                    "category: 학생자치\n"
                    "created: 2026-12-20\n"
                    "updated: 2026-12-21T14:30:00\n"
                    "tags: [test]\n"
                    "---\n\n"
                    "> [!ABSTRACT] test\n> body\n"
                ),
            },
        )
        r = self.client.get("/api/notes/read?path=학생자치/date_test.md")
        self.assertEqual(r.status_code, 200)
        fm = r.json()["frontmatter"]
        self.assertEqual(fm["created"], "2026-12-20")
        self.assertTrue(str(fm["updated"]).startswith("2026-12-21"))

    def test_note_timeline_and_diff(self) -> None:
        self.client.post(
            "/api/notes/archive",
            json={"path": "프로젝트/Alpha Note.md", "reason": "backup before edit", "mode": "snapshot"},
        )
        tl = self.client.get("/api/notes/timeline?path=프로젝트/Alpha Note.md")
        self.assertEqual(tl.status_code, 200)
        events = tl.json()["events"]
        sources = {e["source"] for e in events}
        self.assertIn("git", sources)
        self.assertIn("past", sources)

        git_ev = next(e for e in events if e["source"] == "git")
        diff_res = self.client.get(
            "/api/notes/timeline/diff",
            params={"path": "프로젝트/Alpha Note.md", "source": "git", "ref": git_ev["ref"]},
        )
        self.assertEqual(diff_res.status_code, 200)
        self.assertIn("diff_lines", diff_res.json())
        self.assertIn("stats", diff_res.json())

    def test_plugins_loader_discovery_validation_and_toggle(self) -> None:
        valid_dir = self.plugins_path / "exam-analyzer"
        valid_dir.mkdir(parents=True)
        (valid_dir / "manifest.json").write_text(
            json.dumps({
                "id": "exam-analyzer",
                "name": "시험지 분석기",
                "version": "0.1.0",
                "description": "테스트용 플러그인",
                "permissions": ["vault:read", "vault:write", "inbox:process"],
                "contributes": {"inbox": ["exam"]},
                "default_enabled": False,
            }),
            encoding="utf-8",
        )

        bad_dir = self.plugins_path / "broken-plugin"
        bad_dir.mkdir(parents=True)
        (bad_dir / "manifest.json").write_text(
            json.dumps({
                "id": "wrong-id",
                "name": "깨진 플러그인",
                "version": "0.1.0",
            }),
            encoding="utf-8",
        )

        res = self.client.get("/api/plugins")
        self.assertEqual(res.status_code, 200)
        plugins = {p["id"]: p for p in res.json()["plugins"]}
        self.assertIn("exam-analyzer", plugins)
        self.assertIn("broken-plugin", plugins)
        self.assertTrue(plugins["exam-analyzer"]["valid"])
        self.assertFalse(plugins["exam-analyzer"]["enabled"])
        self.assertFalse(plugins["broken-plugin"]["valid"])
        self.assertTrue(bool(plugins["broken-plugin"]["error"]))

        # Enable valid plugin and confirm persistence
        tog = self.client.post("/api/plugins/exam-analyzer/toggle", json={"enabled": True})
        self.assertEqual(tog.status_code, 200)
        self.assertTrue(tog.json()["plugin"]["enabled"])

        state_file = self.app_data_path / "plugin-state.json"
        self.assertTrue(state_file.is_file())
        self.assertTrue(json.loads(state_file.read_text(encoding="utf-8"))["enabled"]["exam-analyzer"])

        # Re-read confirms persisted state
        plugins_after = {p["id"]: p for p in self.client.get("/api/plugins").json()["plugins"]}
        self.assertTrue(plugins_after["exam-analyzer"]["enabled"])

        # Enabling invalid plugin fails with 400; missing plugin fails with 404
        self.assertEqual(
            self.client.post("/api/plugins/broken-plugin/toggle", json={"enabled": True}).status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/api/plugins/does-not-exist/toggle", json={"enabled": True}).status_code,
            404,
        )

    def test_proposals_lifecycle_and_conflict_guard(self) -> None:
        rel = "프로젝트/Alpha Note.md"
        orig = self.client.get(f"/api/notes/read?path={rel}").json()["content"]

        # Create proposal #1 (explicitly marked for manual review)
        created = self.client.post(
            "/api/proposals",
            json={
                "path": rel,
                "content": orig + "PROPOSED_LINE_1\n",
                "reason": "phase 0 test proposal",
                "source": "mcp",
                "require_review": True,
            },
        )
        self.assertEqual(created.status_code, 201)
        p1_id = created.json()["proposal"]["id"]
        self.assertEqual(created.json()["proposal"]["stats"]["added"], 1)

        health = self.client.get("/api/status").json()
        self.assertEqual(health["app"], "stratum")
        self.assertEqual(health["pending_proposals"], 1)

        listed = self.client.get("/api/proposals?status=pending").json()
        self.assertEqual(listed["pending_count"], 1)
        self.assertEqual(listed["proposals"][0]["id"], p1_id)

        detail = self.client.get(f"/api/proposals/{p1_id}").json()
        self.assertIn("diff_lines", detail)
        self.assertIn("proposed_content", detail)

        # Modify target file externally -> accept must return 409 Conflict
        self.client.post("/api/notes/save", json={"path": rel, "content": orig + "\nCONCURRENT_EDIT\n"})
        conflict = self.client.post(f"/api/proposals/{p1_id}/accept", json={})
        self.assertEqual(conflict.status_code, 409)

        # Reject proposal #1 -> target note untouched
        rej = self.client.post(f"/api/proposals/{p1_id}/reject", json={"note": "stale base"})
        self.assertEqual(rej.status_code, 200)
        self.assertEqual(rej.json()["proposal"]["status"], "rejected")
        cur_after_rej = self.client.get(f"/api/notes/read?path={rel}").json()["content"]
        self.assertIn("CONCURRENT_EDIT", cur_after_rej)
        self.assertNotIn("PROPOSED_LINE_1", cur_after_rej)

        # Create proposal #2 against latest content -> accept updates file & records recovery
        p2 = self.client.post(
            "/api/proposals",
            json={
                "path": rel,
                "content": cur_after_rej + "\nACCEPTED_LINE_2\n",
                "reason": "clean apply",
                "require_review": True,
            },
        ).json()["proposal"]
        acc = self.client.post(f"/api/proposals/{p2['id']}/accept", json={})
        self.assertEqual(acc.status_code, 200)
        self.assertEqual(acc.json()["proposal"]["status"], "accepted")
        updated = self.client.get(f"/api/notes/read?path={rel}").json()["content"]
        self.assertIn("ACCEPTED_LINE_2", updated)
        snaps = self.client.get(f"/api/recovery/list?path={rel}").json()["snapshots"]
        self.assertGreaterEqual(len(snaps), 1)

        # Sensitive file proposal rejected with 403
        sens = self.client.post(
            "/api/proposals",
            json={"path": "프로젝트/password_backup.md", "content": "nope", "reason": "test"},
        )
        self.assertEqual(sens.status_code, 403)

    def test_ui_open_note_endpoint_and_auth_header(self) -> None:
        from server import config

        # Valid open-note request
        ok = self.client.post(
            "/api/ui/open-note",
            json={"path": "프로젝트/Alpha Note.md", "line": 3, "split": "row"},
        )
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["line"], 3)
        self.assertEqual(ok.json()["split"], "row")

        # Missing & traversal
        self.assertEqual(self.client.post("/api/ui/open-note", json={"path": "프로젝트/nope.md"}).status_code, 404)
        self.assertEqual(
            self.client.post("/api/ui/open-note", json={"path": "../../Windows/win.ini"}).status_code,
            400,
        )

        # Token enforcement with X-Stratum-Token
        config.ALLOW_INSECURE_NO_AUTH = False
        config.AUTH_TOKEN = "secret-stratum-tok"
        config.AGENT_TOKEN = "agent-stratum-tok"
        try:
            self.assertEqual(self.client.get("/api/health").status_code, 200)
            self.assertEqual(self.client.get("/api/plugins").status_code, 401)
            self.assertEqual(
                self.client.get("/api/plugins", headers={"X-Obsidian-Next-Token": "secret-stratum-tok"}).status_code,
                401,
            )
            self.assertEqual(
                self.client.get("/api/plugins", headers={"X-Stratum-Token": "secret-stratum-tok"}).status_code,
                200,
            )
        finally:
            config.ALLOW_INSECURE_NO_AUTH = True
            config.AUTH_TOKEN = ""
            config.AGENT_TOKEN = ""

    def test_chat_backend_jsonl_and_rag_context_adapter(self) -> None:
        from server import main as srv_main
        from server.chat_backend import (
            ChatCitation,
            ChatContextScope,
            ChatMessage,
            RagContextAdapter,
            append_jsonl_event,
            read_jsonl_events,
        )

        adapter = RagContextAdapter(srv_main.rag_bridge)
        chunks, citations = adapter.retrieve_context(
            "Note",
            scope=ChatContextScope(folders=["내신"], top_k=5),
        )
        self.assertGreaterEqual(len(chunks), 1)
        self.assertTrue(all(c.path.startswith("내신/") for c in citations))

        log_file = self.app_data_path / "chat" / "session1.jsonl"
        msg = ChatMessage(
            id="m1",
            role="assistant",
            content="Beta Note 확인 완료 [1]",
            created_at="2026-12-23T17:00:00+09:00",
            citations=[ChatCitation(index=1, path="내신/Beta Note.md", title="Beta Note", line=1)],
        )
        append_jsonl_event(log_file, msg.to_dict())
        loaded = read_jsonl_events(log_file)
        self.assertEqual(len(loaded), 1)
        restored = ChatMessage.from_dict(loaded[0])
        self.assertEqual(restored.id, "m1")
        self.assertEqual(restored.citations[0].path, "내신/Beta Note.md")

    def test_inbox_submit_dedup_and_listing(self) -> None:
        src_dir = self.inbox_path / "exam"
        src_dir.mkdir(parents=True, exist_ok=True)
        f1 = src_dir / "math_midterm.pdf"
        f1.write_bytes(b"%PDF-1.4\n%unique exam content\n")
        f2_dup = src_dir / "renamed_copy.pdf"
        f2_dup.write_bytes(b"%PDF-1.4\n%unique exam content\n")
        f_sens = src_dir / "secret_notes.pdf"
        f_sens.write_bytes(b"%PDF-1.4\n%secret\n")

        # First submit registers file inside inbox/exam/
        r1 = self.client.post(
            "/api/inbox/submit",
            json={"file_path": str(f1), "plugin_id": "exam-analyzer"},
        )
        self.assertEqual(r1.status_code, 201)
        self.assertFalse(r1.json()["duplicate"])
        item1 = r1.json()["item"]
        self.assertEqual(item1["subdir"], "exam-analyzer")
        self.assertTrue(Path(item1["inbox_path"]).is_file())

        # Different filename, identical bytes -> deduplicated (HTTP 200)
        r2 = self.client.post(
            "/api/inbox/submit",
            json={"file_path": str(f2_dup), "plugin_id": "exam-analyzer"},
        )
        self.assertEqual(r2.status_code, 200)
        self.assertTrue(r2.json()["duplicate"])
        self.assertEqual(r2.json()["sha256"], r1.json()["sha256"])

        # Sensitive filename blocked
        r3 = self.client.post(
            "/api/inbox/submit",
            json={"file_path": str(f_sens), "plugin_id": "exam-analyzer"},
        )
        self.assertEqual(r3.status_code, 403)

        # Listing & status counter
        listed = self.client.get("/api/inbox/items?status=queued").json()
        self.assertEqual(listed["queued_count"], 1)
        self.assertEqual(len(listed["items"]), 1)
        self.assertEqual(self.client.get("/api/status").json()["queued_inbox"], 1)

    def test_proposals_batch_accept_conflict_isolation(self) -> None:
        # Clean new note proposal
        p_ok = self.client.post(
            "/api/proposals",
            json={
                "path": "프로젝트/BatchNew.md",
                "content": "---\ntitle: BatchNew\n---\n\nhello\n",
                "reason": "batch ok",
                "require_review": True,
            },
        ).json()["proposal"]["id"]

        # Conflicting edit proposal on existing note
        alpha_rel = "프로젝트/Alpha Note.md"
        alpha_abs = self.vault_path / alpha_rel
        orig = alpha_abs.read_text(encoding="utf-8")
        p_conf = self.client.post(
            "/api/proposals",
            json={
                "path": alpha_rel,
                "content": orig + "\nbatch conflict line\n",
                "reason": "batch conflict",
                "require_review": True,
            },
        ).json()["proposal"]["id"]
        alpha_abs.write_text(orig + "\nexternal change\n", encoding="utf-8")

        res = self.client.post(
            "/api/proposals/batch",
            json={"action": "accept", "ids": [p_ok, p_conf], "note": "일괄 검토"},
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["succeeded"], [p_ok])
        self.assertEqual(body["conflicts"], [p_conf])
        self.assertTrue((self.vault_path / "프로젝트" / "BatchNew.md").is_file())

    def test_delete_entry_moves_to_trash_and_records_recovery(self) -> None:
        target = "프로젝트/Orphan Draft.md"
        self.assertTrue((self.vault_path / target).is_file())
        res = self.client.post("/api/entries/delete", json={"path": target})
        self.assertEqual(res.status_code, 200)
        self.assertFalse((self.vault_path / target).exists())
        trash_file = self.vault_path / ".trash" / res.json()["trash_name"]
        self.assertTrue(trash_file.is_file())
        snaps = self.client.get(f"/api/recovery/list?path={target}").json()["snapshots"]
        self.assertGreaterEqual(len(snaps), 1)


if __name__ == "__main__":
    unittest.main()
