"""Standalone stdio MCP server for Stratum.

Works out-of-the-box against any local Markdown vault (STRATUM_VAULT) with zero
external database required. Automatically connects to the running Stratum app
via runtime.json when available, and gracefully falls back to pure-file mode
when Stratum is closed.

Usage:
    python mcp_server/server.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sqlite3
import sys
from pathlib import Path, PureWindowsPath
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


_MCP_FTS_TOKEN_RE = re.compile(r"[\w가-힣]+", re.UNICODE)
_SEMANTIC_LOCAL_MOD: Any = False
_OFFLINE_LSA_ENGINE: Any = None


def _get_semantic_local() -> Any:
    """Lazily import server.semantic_local when running inside the Stratum repo."""
    global _SEMANTIC_LOCAL_MOD
    if _SEMANTIC_LOCAL_MOD is not False:
        return _SEMANTIC_LOCAL_MOD
    try:
        repo_root = str(Path(__file__).resolve().parents[1])
        if repo_root not in sys.path:
            sys.path.append(repo_root)
        from server import semantic_local as _sl  # type: ignore

        _SEMANTIC_LOCAL_MOD = _sl
    except Exception:
        _SEMANTIC_LOCAL_MOD = None
    return _SEMANTIC_LOCAL_MOD


def _get_offline_lsa_engine() -> Any:
    global _OFFLINE_LSA_ENGINE
    if _OFFLINE_LSA_ENGINE is not None:
        return _OFFLINE_LSA_ENGINE
    sl = _get_semantic_local()
    if sl is None:
        return None
    try:
        _OFFLINE_LSA_ENGINE = sl.LocalLsaEngine()
    except Exception:
        _OFFLINE_LSA_ENGINE = None
    return _OFFLINE_LSA_ENGINE


def _resolve_search_index_db() -> Path | None:
    env_db = os.environ.get("STRATUM_SEARCH_INDEX_FILE", "").strip()
    candidates: list[Path] = []
    if env_db:
        candidates.append(Path(env_db).resolve())
    vault_data_dir = stratum_bridge.get_vault_data_dir()
    candidates.append(vault_data_dir / "cache" / "vault_index.sqlite")
    app_dir = stratum_bridge.get_app_data_dir()
    candidates.append(app_dir / "cache" / "vault_index.sqlite")
    candidates.append(app_dir / "vault_index.sqlite")
    for p in candidates:
        if p.is_file():
            return p
    return None


def _resolve_offline_section(
    conn: sqlite3.Connection,
    tables: set[str],
    rel: str,
    body: str,
    query_low: str,
    low_tokens: list[str],
    preferred_section_id: str = "",
) -> tuple[str, int, str]:
    """Return (matched_section, line, snippet) from note_sections when present."""
    if "note_sections" in tables:
        if preferred_section_id:
            try:
                sec = conn.execute(
                    "SELECT heading, start_line, text FROM note_sections WHERE section_id = ?",
                    (preferred_section_id,),
                ).fetchone()
                if sec is not None:
                    heading = str(sec["heading"] or "개요")
                    start_line = int(sec["start_line"] or 1)
                    sec_text = str(sec["text"] or "")
                    offset = start_line if heading != "개요" else start_line - 1
                    for ln, line in enumerate(sec_text.splitlines(), start=1):
                        ll = line.lower()
                        if (query_low and query_low in ll) or any(tok in ll for tok in low_tokens):
                            return heading, offset + ln, line.strip()[:200]
                    for ln, line in enumerate(sec_text.splitlines(), start=1):
                        s = line.strip()
                        if s:
                            return heading, offset + ln, s[:200]
                    return heading, start_line, heading[:200]
            except sqlite3.Error:
                pass
        try:
            secs = conn.execute(
                "SELECT heading, start_line, text FROM note_sections WHERE rel_path = ? ORDER BY section_idx",
                (rel,),
            ).fetchall()
            best_sc = -1
            best_sec: sqlite3.Row | None = None
            for s in secs:
                hl = str(s["heading"] or "").lower()
                tl = str(s["text"] or "").lower()
                sc = 0
                if query_low and query_low in hl:
                    sc += 10
                if query_low and query_low in tl:
                    sc += 6
                for tok in low_tokens:
                    if tok in hl:
                        sc += 4
                    if tok in tl:
                        sc += 2
                if sc > best_sc:
                    best_sc = sc
                    best_sec = s
            if best_sec is not None and best_sc > 0:
                heading = str(best_sec["heading"] or "개요")
                start_line = int(best_sec["start_line"] or 1)
                sec_text = str(best_sec["text"] or "")
                offset = start_line if heading != "개요" else start_line - 1
                for ln, line in enumerate(sec_text.splitlines(), start=1):
                    ll = line.lower()
                    if (query_low and query_low in ll) or any(tok in ll for tok in low_tokens):
                        return heading, offset + ln, line.strip()[:200]
                return heading, start_line, heading[:200]
        except sqlite3.Error:
            pass

    for ln, line in enumerate(body.splitlines(), start=1):
        ll = line.lower()
        if (query_low and query_low in ll) or any(tok in ll for tok in low_tokens):
            return f"Line {ln}", ln, line.strip()[:200]
    for ln, line in enumerate(body.splitlines(), start=1):
        s = line.strip()
        if s and not s.startswith("#"):
            return f"Line {ln}", ln, s[:200]
    return "", 0, ""


def _search_via_fts5(
    vault: Path,
    query: str,
    limit: int,
    *,
    mode: str = "hybrid",
    category: str = "",
    include_past: bool = False,
) -> tuple[list[dict[str, Any]], str] | None:
    """Query Stratum's local SQLite FTS5 + Trigram + Alias (+ Section LSA RRF in hybrid mode)."""
    db_path = _resolve_search_index_db()
    if db_path is None:
        return None
    sl = _get_semantic_local()
    if sl is not None:
        tokens = sl.expand_query_tokens(query)
    else:
        tokens = _MCP_FTS_TOKEN_RE.findall(query or "")
    if not tokens:
        return None
    safe_limit = max(1, min(int(limit or 10), 50))
    safe_mode = "text" if str(mode or "hybrid").strip().lower() == "text" else "hybrid"
    cat_filter = "" if category in ("", "전체", "All") else category
    q_low = (query or "").strip().lower()
    expanded_tokens: list[str] = list(dict.fromkeys(tokens))
    alias_terms: list[str] = []
    fetch_k = max(30, safe_limit * 2)

    try:
        conn = sqlite3.connect(str(db_path), timeout=2.0)
        conn.row_factory = sqlite3.Row
        try:
            tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "notes_fts" not in tables or "notes" not in tables:
                return None

            # Expand with Vault term_aliases when Schema v2 table exists
            if "term_aliases" in tables:
                cand_keys = list(dict.fromkeys([q_low] + [t.lower() for t in tokens if len(t) >= 2]))[:16]
                if cand_keys:
                    ph = ", ".join("?" for _ in cand_keys)
                    arows = conn.execute(
                        f"SELECT alias_display FROM term_aliases WHERE term_norm IN ({ph}) LIMIT 12",
                        cand_keys,
                    ).fetchall()
                    for ar in arows:
                        disp = str(ar["alias_display"] or "").strip()
                        if disp and disp.lower() not in q_low and disp not in alias_terms:
                            alias_terms.append(disp)
                            extra_toks = sl.expand_query_tokens(disp) if sl is not None else _MCP_FTS_TOKEN_RE.findall(disp)
                            for at in extra_toks:
                                if at not in expanded_tokens:
                                    expanded_tokens.append(at)
                            if len(alias_terms) >= 4:
                                break

            where_parts: list[str] = []
            where_params: list[Any] = []
            if not include_past:
                where_parts.append("n.is_past = 0")
            if cat_filter:
                where_parts.append("n.category = ?")
                where_params.append(cat_filter)
            where_sql = ("AND " + " AND ".join(where_parts)) if where_parts else ""

            # Signal 1: FTS5 BM25F
            fts_cols = [str(r[1]) for r in conn.execute("PRAGMA table_info(notes_fts)").fetchall()]
            is_v2_fts = len(fts_cols) >= 6
            bm25_expr = (
                "-bm25(notes_fts, 0.0, 10.0, 6.0, 5.0, 3.0, 1.0)"
                if is_v2_fts
                else "-bm25(notes_fts, 10.0, 4.0, 1.0)"
            )
            fts_terms: list[str] = []
            for t in expanded_tokens[:16]:
                cleaned = re.sub(r'["\'*]+', "", t or "").strip()
                if cleaned:
                    fts_terms.append(f'"{cleaned}"*')
            fts_query = " OR ".join(fts_terms)
            bm25_rows: list[sqlite3.Row] = []
            if fts_query:
                bm25_rows = conn.execute(
                    f"""
                    SELECT n.*, {bm25_expr} AS rank_score
                    FROM notes_fts
                    JOIN notes n ON n.rel_path = notes_fts.rel_path
                    WHERE notes_fts MATCH ? {where_sql}
                    ORDER BY rank_score DESC
                    LIMIT ?
                    """,
                    [fts_query] + where_params + [fetch_k],
                ).fetchall()

            # Signal 2: FTS5 Trigram (always run when terms >= 3 chars for better Korean compound ranking)
            tri_rows: list[sqlite3.Row] = []
            if "notes_fts_trigram" in tables:
                tri_terms: list[str] = []
                for term in [query.strip(), re.sub(r"\s+", "", query.strip())] + expanded_tokens + alias_terms:
                    cleaned = re.sub(r'["\']+', "", term or "").strip()
                    if len(cleaned) >= 3 and cleaned not in tri_terms:
                        tri_terms.append(cleaned)
                if tri_terms:
                    tri_query = " OR ".join(f'"{t}"' for t in tri_terms[:10])
                    tri_cols = [str(r[1]) for r in conn.execute("PRAGMA table_info(notes_fts_trigram)").fetchall()]
                    tri_bm25 = (
                        "-bm25(notes_fts_trigram, 0.0, 8.0, 5.0, 4.0, 1.0)"
                        if len(tri_cols) >= 5
                        else "-bm25(notes_fts_trigram)"
                    )
                    try:
                        tri_rows = conn.execute(
                            f"""
                            SELECT n.*, {tri_bm25} AS rank_score
                            FROM notes_fts_trigram
                            JOIN notes n ON n.rel_path = notes_fts_trigram.rel_path
                            WHERE notes_fts_trigram MATCH ? {where_sql}
                            ORDER BY rank_score DESC
                            LIMIT ?
                            """,
                            [tri_query] + where_params + [fetch_k],
                        ).fetchall()
                    except sqlite3.OperationalError:
                        tri_rows = []

            # Signal 3: Section LSA (in hybrid mode when Schema v2 tables and NumPy are available)
            lsa_hits: list[tuple[str, float, str]] = []
            if safe_mode == "hybrid" and "section_lsa" in tables and "lsa_model_meta" in tables:
                lsa = _get_offline_lsa_engine()
                if lsa is not None:
                    allowed_paths: set[str] | None = None
                    if not include_past or cat_filter:
                        ap_where: list[str] = []
                        ap_params: list[Any] = []
                        if not include_past:
                            ap_where.append("is_past = 0")
                        if cat_filter:
                            ap_where.append("category = ?")
                            ap_params.append(cat_filter)
                        allowed_paths = {
                            str(r["rel_path"])
                            for r in conn.execute(
                                f"SELECT rel_path FROM notes WHERE {' AND '.join(ap_where)}",
                                ap_params,
                            ).fetchall()
                        }
                    expanded_query_text = " ".join([query.strip()] + alias_terms)
                    try:
                        lsa_hits = lsa.search_sections(
                            conn,
                            str(db_path),
                            expanded_query_text,
                            allowed_paths=allowed_paths,
                            top_k=fetch_k,
                        )
                    except Exception:
                        lsa_hits = []

            row_map: dict[str, sqlite3.Row] = {}
            raw_score_map: dict[str, float] = {}
            bm25_paths: list[str] = []
            tri_paths: list[str] = []
            lsa_sim_map: dict[str, float] = {}
            lsa_sec_map: dict[str, str] = {}

            for r in bm25_rows:
                rel = str(r["rel_path"])
                row_map[rel] = r
                raw_score_map[rel] = max(raw_score_map.get(rel, 0.0), max(0.01, float(r["rank_score"] or 0.0)))
                bm25_paths.append(rel)
            for r in tri_rows:
                rel = str(r["rel_path"])
                row_map.setdefault(rel, r)
                raw_score_map[rel] = max(raw_score_map.get(rel, 0.0), max(0.01, float(r["rank_score"] or 0.0)) * 0.85)
                tri_paths.append(rel)
            for rel, sim, sec_id in lsa_hits:
                lsa_sim_map[rel] = sim
                lsa_sec_map[rel] = sec_id

            # Weighted RRF fusion (k = 60.0)
            rrf_k = 60.0
            rrf_scores: dict[str, float] = {}
            signals: list[tuple[float, list[str]]] = [
                (1.0, bm25_paths),
                (0.7, tri_paths),
            ]
            if safe_mode == "hybrid" and lsa_hits:
                signals.append((1.2, [rel for rel, _, _ in lsa_hits]))

            for weight, ranked_paths in signals:
                for rank, rel in enumerate(ranked_paths, start=1):
                    rrf_scores[rel] = rrf_scores.get(rel, 0.0) + weight / (rrf_k + rank)

            if not rrf_scores:
                return None

            ordered_all = sorted(rrf_scores.items(), key=lambda x: -x[1])
            missing_rels = [rel for rel, _ in ordered_all[:fetch_k] if rel not in row_map]
            if missing_rels:
                ph = ", ".join("?" for _ in missing_rels)
                for r in conn.execute(f"SELECT * FROM notes WHERE rel_path IN ({ph})", missing_rels).fetchall():
                    row_map[str(r["rel_path"])] = r

            low_tokens = [t.lower() for t in expanded_tokens if len(t) >= 2]
            hits: list[dict[str, Any]] = []
            bm25_set = set(bm25_paths)
            tri_set = set(tri_paths)
            used_trigram = False
            used_lsa = False

            for rel, rrf in ordered_all:
                if stratum_bridge._is_sensitive_path(rel):
                    continue
                if not (vault / rel).is_file():
                    continue
                row = row_map.get(rel)
                if row is None:
                    continue
                body = str(row["body"] or "")
                sec_heading, line_no, snippet = _resolve_offline_section(
                    conn,
                    tables,
                    rel,
                    body,
                    q_low,
                    low_tokens,
                    preferred_section_id=lsa_sec_map.get(rel, ""),
                )
                if rel in tri_set and rel not in bm25_set:
                    used_trigram = True
                if rel in lsa_sim_map:
                    used_lsa = True
                raw_sc = raw_score_map.get(rel, 0.0)
                hits.append(
                    {
                        "path": rel,
                        "title": str(row["title"] or Path(rel).stem),
                        "category": str(row["category"] or "") if "category" in row.keys() else "",
                        "score": round(raw_sc if raw_sc > 0.0 else rrf, 4),
                        "rrf_score": round(rrf, 5),
                        "similarity": round(max(0.0, float(lsa_sim_map.get(rel, 0.0))), 4),
                        "graph_boosted": False,
                        "matched_section": sec_heading,
                        "line": line_no,
                        "snippet": snippet or (str(row["summary"] or "")[:200] if "summary" in row.keys() else ""),
                    }
                )
                if len(hits) >= safe_limit:
                    break
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    if not hits:
        return None
    if used_lsa:
        engine = "sqlite-fts5-trigram-lsa" if "notes_fts_trigram" in tables else "sqlite-fts5-lsa"
    elif used_trigram:
        engine = "sqlite-fts5-trigram"
    else:
        engine = "sqlite-fts5"
    return hits, engine


@server.tool()
def search_wiki(
    query: str,
    limit: int = 10,
    mode: str = "hybrid",
    category: str = "",
    use_graph: bool = True,
    include_past: bool = False,
) -> str:
    """Search Markdown notes in STRATUM_VAULT with full Zero-Model RRF (live app /api/search first, offline SQLite FTS5+Trigram+Alias+LSA fallback)."""
    vault = stratum_bridge.get_vault_root()
    if not vault.is_dir():
        return _json({"ok": False, "error": f"Vault directory not found: {vault}", "results": []})
    q = (query or "").strip().lower()
    if not q:
        return _json({"ok": False, "error": "Query is required", "results": []})

    safe_limit = max(1, min(int(limit or 10), 50))
    safe_mode = "text" if str(mode or "hybrid").strip().lower() == "text" else "hybrid"

    # 1) Live Stratum app bridge (full 4-Signal RRF including 2-Hop Graph PPR & optional external embeddings)
    live_res = stratum_bridge.search_notes(
        query,
        mode=safe_mode,
        category=category,
        top_k=safe_limit,
        use_graph=use_graph,
        include_past=include_past,
    )
    if live_res is not None:
        return _json(live_res)

    # 2) Offline SQLite derived index (FTS5 BM25F + Trigram + Alias + Section LSA RRF)
    fts_res = _search_via_fts5(
        vault,
        query,
        safe_limit,
        mode=safe_mode,
        category=category,
        include_past=include_past,
    )
    if fts_res is not None:
        fts_hits, engine = fts_res
        return _json(
            {
                "ok": True,
                "mode": "offline",
                "search_mode": safe_mode,
                "query": query,
                "count": len(fts_hits[:safe_limit]),
                "results": fts_hits[:safe_limit],
                "bridge_paths": [],
                "engine": engine,
            }
        )

    # 3) Pure-file fallback when no index DB exists yet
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
    return _json({"ok": True, "mode": "offline", "query": query, "count": len(hits[:safe_limit]), "results": hits[:safe_limit]})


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
def inbox_submit(file_path: str, plugin: str = "general") -> str:
    """Submit a file already inside Stratum's INBOX_DIR into the automation queue for a plugin."""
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


def _default_app_data_dir() -> Path:
    env_dir = os.environ.get("STRATUM_APP_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return (Path(base) / "stratum").resolve()


def _read_plugin_state(state_file: Path) -> dict[str, bool]:
    if not state_file.is_file():
        return {}
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        raw = data.get("enabled") if isinstance(data, dict) else {}
        if not isinstance(raw, dict):
            return {}
        return {str(k): bool(v) for k, v in raw.items()}
    except Exception:
        return {}


def _resolve_mcp_entry(plugin_dir: Path, raw_rel: str) -> Path | None:
    rel = (raw_rel or "").strip()
    if not rel:
        return None
    norm = rel.replace("\\", "/")
    if norm.startswith("/") or "\x00" in norm:
        return None
    wp = PureWindowsPath(rel)
    if wp.is_absolute() or wp.drive:
        return None
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p == ".." for p in parts):
        return None
    resolved_dir = plugin_dir.resolve()
    candidate = (resolved_dir / "/".join(parts)).resolve()
    try:
        candidate.relative_to(resolved_dir)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def load_plugin_mcp_tools(
    server_obj: Any,
    bridge_mod: Any,
    *,
    plugins_dirs: list[Path] | None = None,
    state_file: Path | None = None,
) -> list[str]:
    """Dynamically register MCP tools declared via manifest entry.mcp for enabled plugins."""
    project_root = _MCP_DIR.parent
    app_data = _default_app_data_dir()
    if plugins_dirs is None:
        bundled = Path(os.environ.get("STRATUM_PLUGINS_DIR", str(project_root / "plugins"))).resolve()
        user_dir = Path(os.environ.get("STRATUM_USER_PLUGINS_DIR", str(app_data / "plugins"))).resolve()
        dirs = [bundled]
        if user_dir != bundled:
            dirs.append(user_dir)
    else:
        dirs = [Path(d).resolve() for d in plugins_dirs]

    resolved_state = (
        Path(state_file).resolve()
        if state_file is not None
        else Path(os.environ.get("STRATUM_PLUGIN_STATE_FILE", str(app_data / "plugin-state.json"))).resolve()
    )
    enabled_map = _read_plugin_state(resolved_state)

    manifests: dict[str, tuple[Path, dict[str, Any]]] = {}
    for root in dirs:
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir() or entry.name.startswith((".", "_")):
                continue
            mf = entry / "manifest.json"
            if not mf.is_file():
                continue
            try:
                raw = json.loads(mf.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(raw, dict):
                continue
            pid = str(raw.get("id") or "").strip()
            if not pid or pid != entry.name:
                continue
            manifests[pid] = (entry.resolve(), raw)

    registered: list[str] = []
    for pid, (pdir, raw) in sorted(manifests.items()):
        default_enabled = bool(raw.get("default_enabled", False))
        if not enabled_map.get(pid, default_enabled):
            continue
        entry_cfg = raw.get("entry")
        if not isinstance(entry_cfg, dict):
            continue
        mcp_file = _resolve_mcp_entry(pdir, str(entry_cfg.get("mcp") or ""))
        if mcp_file is None:
            continue
        try:
            mod_name = f"stratum_plugin_mcp_{pid.replace('-', '_')}"
            spec = importlib.util.spec_from_file_location(mod_name, str(mcp_file))
            if spec is None or spec.loader is None:
                continue
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            reg_fn = getattr(mod, "register_mcp_tools", None)
            if callable(reg_fn):
                names = reg_fn(server_obj, bridge_mod) or []
                registered.extend(str(n) for n in names)
        except Exception:
            continue
    return registered


LOADED_PLUGIN_MCP_TOOLS = load_plugin_mcp_tools(server, stratum_bridge)


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
