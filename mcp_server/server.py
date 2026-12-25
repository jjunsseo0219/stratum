"""Standalone stdio MCP server for Stratum.

Works out-of-the-box against any local Markdown vault (STRATUM_VAULT) with zero
external database required. Automatically connects to the running Stratum app
via runtime.json when available, and gracefully falls back to pure-file mode
when Stratum is closed.

Usage:
    python mcp_server/server.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

# Ensure this directory is importable regardless of cwd
_MCP_DIR = Path(__file__).resolve().parent
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import stratum_bridge  # noqa: E402

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:  # mcp 1.x fallback
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore[no-redef]

server = _MCPServer("stratum")


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _iter_markdown_files(vault_root: Path):
    skip = stratum_bridge.SKIP_DIRS
    for root, dirs, files in os.walk(vault_root):
        dirs[:] = [d for d in sorted(dirs) if d not in skip and not d.startswith(".")]
        for fname in sorted(files):
            if not fname.lower().endswith(".md"):
                continue
            if stratum_bridge._is_sensitive_name(fname):
                continue
            yield Path(root) / fname


@server.tool()
def search_wiki(query: str, limit: int = 10) -> str:
    """Search Markdown notes in STRATUM_VAULT by title and content keywords."""
    vault = stratum_bridge.get_vault_root()
    if not vault.is_dir():
        return _json({"ok": False, "error": f"Vault directory not found: {vault}", "results": []})
    q = (query or "").strip().lower()
    if not q:
        return _json({"ok": False, "error": "Query is required", "results": []})
    tokens = [t for t in q.split() if t]
    hits: list[dict[str, Any]] = []
    for fp in _iter_markdown_files(vault):
        try:
            text = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = fp.resolve().relative_to(vault).as_posix()
        low_title = fp.stem.lower()
        low_text = text.lower()
        score = 0
        for tok in tokens:
            if tok in low_title:
                score += 5
            score += low_text.count(tok)
        if score <= 0:
            continue
        snippet = ""
        for line in text.splitlines():
            if any(tok in line.lower() for tok in tokens):
                snippet = line.strip()[:180]
                break
        hits.append({"path": rel, "title": fp.stem, "score": score, "snippet": snippet})
    hits.sort(key=lambda x: (-x["score"], x["path"]))
    return _json({"ok": True, "query": query, "count": len(hits[:limit]), "results": hits[:limit]})


@server.tool()
def read_wiki_note(path: str) -> str:
    """Read a Markdown note from STRATUM_VAULT by vault-relative path."""
    vault = stratum_bridge.get_vault_root()
    try:
        rel = stratum_bridge.normalize_vault_rel_path(path, vault)
        if not rel.lower().endswith(".md"):
            return _json({"ok": False, "error": "Only .md notes may be read"})
        fp = (vault / rel).resolve()
        if not fp.is_file():
            return _json({"ok": False, "error": f"Note not found: {rel}"})
        content = fp.read_text(encoding="utf-8", errors="replace")
        return _json({"ok": True, "path": rel, "content": content})
    except Exception as exc:
        return _json({"ok": False, "error": str(exc)})


@server.tool()
def open_note(path: str, line: int = 0, split: str = "") -> str:
    """Open a note inside the running Stratum UI (via runtime.json bridge)."""
    return _json(stratum_bridge.open_note(path=path, line=line, split=split))


@server.tool()
def propose_edit(
    path: str,
    new_content: str,
    reason: str = "",
    source: str = "mcp",
    require_review: bool = False,
) -> str:
    """Submit an AI edit proposal for human review and 3-way Decision Audit Trail.

    Never overwrites the target note directly; writes proposals/*.json so the
    user can review, edit before accepting, or reject in Stratum.
    """
    return _json(
        stratum_bridge.propose_edit(
            path=path,
            content=new_content,
            reason=reason,
            source=source,
            require_review=require_review,
        )
    )


@server.tool()
def list_pending_reviews() -> str:
    """List pending AI edit proposals and notes marked for review."""
    return _json(stratum_bridge.list_pending_reviews())


@server.tool()
def inbox_submit(file_path: str, plugin: str = "office-converter") -> str:
    """Submit a file already inside Stratum's INBOX_DIR into the automation queue."""
    return _json(stratum_bridge.inbox_submit(file_path=file_path, plugin_id=plugin))


@server.tool()
def automation_status(limit: int = 20) -> str:
    """Inspect Stratum's background automation worker status and recent logs."""
    return _json(stratum_bridge.automation_status(limit=limit))


@server.tool()
def automation_run_now(force_immediate: bool = True) -> str:
    """Trigger one immediate cycle of Stratum's automation worker."""
    return _json(stratum_bridge.automation_run_now(force_immediate=force_immediate))


@server.tool()
def handoff_create(
    title: str,
    assignee: str = "에이전트 B",
    status: str = "대기",
    area: str = "문서·위키",
    priority: str = "보통",
    summary: str = "",
    link: str = "",
    due_date: str = "",
    body: str = "",
    box: str = "",
    source: str = "gemini",
) -> str:
    """Create a pure-Markdown handoff Kanban card."""
    return _json(
        stratum_bridge.handoff_create(
            title=title,
            assignee=assignee,
            status=status,
            area=area,
            priority=priority,
            summary=summary,
            link=link,
            due_date=due_date,
            body=body,
            box=box,
            source=source,
        )
    )


@server.tool()
def handoff_update(
    card_id: str,
    status: str = "",
    assignee: str = "",
    area: str = "",
    priority: str = "",
    title: str = "",
    summary: str = "",
    link: str = "",
    due_date: str = "",
    append_note: str = "",
) -> str:
    """Update a handoff Kanban card (auto-moves completed cards to done/)."""
    return _json(
        stratum_bridge.handoff_update(
            card_id=card_id,
            status=status,
            assignee=assignee,
            area=area,
            priority=priority,
            title=title,
            summary=summary,
            link=link,
            due_date=due_date,
            append_note=append_note,
        )
    )


@server.tool()
def handoff_list(status: str = "", assignee: str = "", area: str = "") -> str:
    """List handoff Kanban cards with optional filters."""
    return _json(stratum_bridge.handoff_list(status=status, assignee=assignee, area=area))


@server.tool()
def exam_analyze(
    item_id: str = "",
    file_path: str = "",
    dpi: int = 165,
    jpeg_quality: int = 75,
) -> str:
    """Queue or run the exam-analyzer plugin on a PDF or image file inside INBOX_DIR."""
    return _json(
        stratum_bridge.exam_analyze(
            item_id=item_id,
            file_path=file_path,
            dpi=dpi,
            jpeg_quality=jpeg_quality,
        )
    )


@server.tool()
def office_convert(
    item_id: str = "",
    file_path: str = "",
    category: str = "프로젝트",
    render_pdf: bool = True,
) -> str:
    """Queue or run the office-converter plugin on HWP/HWPX/DOCX/PPTX/XLSX/CSV inside INBOX_DIR."""
    return _json(
        stratum_bridge.office_convert(
            item_id=item_id,
            file_path=file_path,
            category=category,
            render_pdf=render_pdf,
        )
    )


@server.tool()
def vault_lint() -> str:
    """Run vault lint (broken links, orphan notes, schema checks)."""
    return _json(stratum_bridge.vault_lint())


@server.tool()
def vault_chronicle(
    period: str = "all",
    category: str = "",
    include_lint: bool = False,
    limit: int = 200,
) -> str:
    """Query Stratum's Decision Chronicle (changelog, proposal audit, logs, past/, Git)."""
    return _json(
        stratum_bridge.vault_chronicle(
            period=period,
            category=category,
            include_lint=include_lint,
            limit=limit,
        )
    )


@server.tool()
def generate_chronicle_report(
    period: str = "quarter",
    category: str = "",
    include_lint: bool = False,
    save_to_vault: bool = False,
) -> str:
    """Generate a retrospective Markdown report from the Decision Chronicle.

    When save_to_vault=True, routes through Stratum's proposal queue rather than
    overwriting vault files directly.
    """
    return _json(
        stratum_bridge.generate_chronicle_report(
            period=period,
            category=category,
            include_lint=include_lint,
            save_to_vault=save_to_vault,
        )
    )


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
