"""Built-in SQLite FTS5 + Trigram + Alias + Section LSA + Graph PPR derived search index.

Supports a 3-tier progressive stack inside a single derived cache (`vault_index.sqlite`):
- Tier 0 (Zero-Model, default): FTS5 BM25F + FTS5 Trigram + Vault Aliases + NumPy Section LSA + 2-Hop Graph PPR
- Tier 1 (Reserved slot): optional lightweight static embeddings (e.g., Model2Vec)
- Tier 2 (Optional neural): Ollama / OpenAI-compatible HTTP embeddings fused via RRF
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import config
from .hebbian_graph import HebbianGraphService
from .semantic_local import (
    LocalLsaEngine,
    compute_graph_ppr,
    expand_query_tokens,
    extract_term_aliases,
    normalize_alias_key,
    normalize_ko_token,
    split_markdown_sections,
    tokenize_for_index,
)
from .vault_service import VaultService, extract_summary, normalize_tags, parse_frontmatter

VALID_PROVIDERS = ("fts5", "ollama", "openai-compatible")
SCHEMA_VERSION = 3

DEFAULT_SEARCH_CONFIG: dict[str, Any] = {
    "provider": "fts5",
    "base_url": "http://127.0.0.1:11434",
    "model": "bge-m3",
    "api_key": "",
}

_FTS_TOKEN_RE = re.compile(r"[\w가-힣]+", re.UNICODE)
_ALIAS_SOURCE_PRIORITY = {"frontmatter": 0, "wikilink": 1, "gloss": 2}


def _normalize_config(raw: dict[str, Any] | None, existing: dict[str, Any] | None = None) -> dict[str, Any]:
    base = dict(DEFAULT_SEARCH_CONFIG)
    if isinstance(existing, dict):
        base.update(existing)
    src = raw if isinstance(raw, dict) else {}

    provider = str(src.get("provider", base["provider"]) or "fts5").strip().lower()
    if provider not in VALID_PROVIDERS:
        provider = "fts5"

    base_url = str(src.get("base_url", base["base_url"]) or "").strip().rstrip("/")
    if not base_url:
        base_url = str(DEFAULT_SEARCH_CONFIG["base_url"])

    model = str(src.get("model", base["model"]) or "").strip()

    if "api_key" in src:
        incoming_key = src.get("api_key")
        if incoming_key is None:
            api_key = str(base.get("api_key") or "")
        else:
            api_key = str(incoming_key).strip()
    else:
        api_key = str(base.get("api_key") or "")

    return {
        "provider": provider,
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
    }


def _build_fts_query(tokens: list[str]) -> str:
    if not tokens:
        return ""
    seen: set[str] = set()
    escaped: list[str] = []
    for tok in tokens:
        cleaned = re.sub(r'["\'*]+', "", tok or "").strip()
        if not cleaned:
            continue
        low = cleaned.lower()
        if low in seen:
            continue
        seen.add(low)
        escaped.append(f'"{cleaned}"*')
        if len(escaped) >= 16:
            break
    return " OR ".join(escaped)


def _build_trigram_query(terms: list[str]) -> str:
    seen: set[str] = set()
    escaped: list[str] = []
    for term in terms:
        cleaned = re.sub(r'["\']+', "", term or "").strip()
        if len(cleaned) < 3:
            continue
        low = cleaned.lower()
        if low in seen:
            continue
        seen.add(low)
        escaped.append(f'"{cleaned}"')
        if len(escaped) >= 10:
            break
    return " OR ".join(escaped)


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    denom = math.sqrt(na) * math.sqrt(nb)
    if denom <= 0.0:
        return 0.0
    return dot / denom


def _extract_snippet(query: str, tokens: list[str], body: str, *, start_line_offset: int = 0) -> tuple[str, int]:
    q_low = (query or "").strip().lower()
    tok_low = [t.lower() for t in tokens if t and len(t) >= 2]
    for ln, line in enumerate(body.splitlines(), start=1):
        low = line.lower()
        if (q_low and q_low in low) or any(t in low for t in tok_low):
            return line.strip()[:260], start_line_offset + ln
    for ln, line in enumerate(body.splitlines(), start=1):
        s = line.strip()
        if s and not s.startswith("#"):
            return s[:260], start_line_offset + ln
    for ln, line in enumerate(body.splitlines(), start=1):
        s = line.strip()
        if s:
            return s[:260], start_line_offset + ln
    return "", start_line_offset


def _request_embedding(text: str, cfg: dict[str, Any], timeout: float = 4.0) -> list[float]:
    provider = str(cfg.get("provider") or "fts5")
    base_url = str(cfg.get("base_url") or "").rstrip("/")
    model = str(cfg.get("model") or "").strip()
    api_key = str(cfg.get("api_key") or "").strip()

    if provider == "fts5":
        raise RuntimeError("Semantic provider is disabled (fts5 mode).")
    if not base_url:
        raise ValueError("base_url is required for semantic embedding provider.")
    if not model:
        raise ValueError("model is required for semantic embedding provider.")
    if not base_url.startswith(("http://", "https://")):
        raise ValueError("base_url must start with http:// or https://")

    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if provider == "ollama":
        url = f"{base_url}/api/embeddings"
        payload = {"model": model, "prompt": text[:4000]}
    else:
        url = f"{base_url}/embeddings" if base_url.endswith("/v1") else f"{base_url}/v1/embeddings"
        payload = {"model": model, "input": text[:4000]}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Embedding HTTP {exc.code}: {exc.reason}") from exc
    except Exception as exc:
        raise RuntimeError(f"Embedding request failed: {exc}") from exc

    data = json.loads(raw)
    vec: Any = None
    if isinstance(data, dict):
        if isinstance(data.get("embedding"), list):
            vec = data["embedding"]
        elif isinstance(data.get("data"), list) and data["data"] and isinstance(data["data"][0], dict):
            vec = data["data"][0].get("embedding")
    if not isinstance(vec, list) or not vec:
        raise RuntimeError("Embedding response did not contain a valid vector.")
    return [float(x) for x in vec]


def _request_embeddings_batch(texts: list[str], cfg: dict[str, Any], timeout: float = 12.0) -> list[list[float]]:
    if not texts:
        return []
    provider = str(cfg.get("provider") or "fts5")
    base_url = str(cfg.get("base_url") or "").rstrip("/")
    model = str(cfg.get("model") or "").strip()
    api_key = str(cfg.get("api_key") or "").strip()

    if provider == "fts5":
        raise RuntimeError("Semantic provider is disabled (fts5 mode).")
    if not base_url:
        raise ValueError("base_url is required for semantic embedding provider.")
    if not model:
        raise ValueError("model is required for semantic embedding provider.")
    if not base_url.startswith(("http://", "https://")):
        raise ValueError("base_url must start with http:// or https://")

    trimmed = [t[:4000] for t in texts]
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if provider == "ollama":
        url = f"{base_url}/api/embed"
        payload = {"model": model, "input": trimmed}
    else:
        url = f"{base_url}/embeddings" if base_url.endswith("/v1") else f"{base_url}/v1/embeddings"
        payload = {"model": model, "input": trimmed}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if provider == "ollama" and exc.code in (404, 405):
            return [_request_embedding(t, cfg, timeout=timeout) for t in trimmed]
        raise RuntimeError(f"Embedding HTTP {exc.code}: {exc.reason}") from exc
    except Exception as exc:
        raise RuntimeError(f"Embedding request failed: {exc}") from exc

    data = json.loads(raw)
    vecs: list[list[float]] = []
    if isinstance(data, dict):
        if isinstance(data.get("embeddings"), list):
            for item in data["embeddings"]:
                if isinstance(item, list) and item:
                    vecs.append([float(x) for x in item])
        elif isinstance(data.get("data"), list):
            items = sorted(
                (it for it in data["data"] if isinstance(it, dict)),
                key=lambda it: int(it.get("index", 0)),
            )
            for item in items:
                emb = item.get("embedding")
                if isinstance(emb, list) and emb:
                    vecs.append([float(x) for x in emb])
    if len(vecs) != len(trimmed):
        if provider == "ollama":
            return [_request_embedding(t, cfg, timeout=timeout) for t in trimmed]
        raise RuntimeError("Embedding batch response count mismatch.")
    return vecs


class SearchIndex:
    """SQLite FTS5/Trigram/Alias + NumPy Section LSA + Graph PPR + optional HTTP embeddings."""

    def __init__(self, vault: VaultService) -> None:
        self.vault = vault
        self._lock = threading.RLock()
        self._has_fts5: bool | None = None
        self._has_trigram: bool | None = None
        self._last_error = ""
        self._schema_initialized_paths: set[str] = set()
        self._dirty = True
        self._synced_include_past = False
        self._synced_db_path = ""
        self._vec_cache: tuple[str, str, str, int, int, list[str], Any] | None = None
        self._lsa = LocalLsaEngine()
        self._lsa_needs_refit = False
        self.hebbian = HebbianGraphService(vault, self)

    def mark_dirty(self) -> None:
        with self._lock:
            self._dirty = True
            self._vec_cache = None

    def get_config(self) -> dict[str, Any]:
        cfg_file = config.SEARCH_CONFIG_FILE
        if not cfg_file.is_file():
            return dict(DEFAULT_SEARCH_CONFIG)
        try:
            parsed = json.loads(cfg_file.read_text(encoding="utf-8"))
            return _normalize_config(parsed)
        except Exception:
            return dict(DEFAULT_SEARCH_CONFIG)

    def get_public_config(self, *, include_base_url: bool = True) -> dict[str, Any]:
        cfg = self.get_config()
        out: dict[str, Any] = {
            "provider": cfg["provider"],
            "model": cfg["model"],
            "has_api_key": bool(cfg.get("api_key")),
            "stats": self.stats(),
        }
        if include_base_url:
            out["base_url"] = cfg["base_url"]
        return out

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            existing = self.get_config()
            if isinstance(patch, dict) and patch.get("clear_api_key"):
                merged_patch = {**patch, "api_key": ""}
            else:
                merged_patch = patch
            normalized = _normalize_config(merged_patch, existing=existing)
            cfg_file = config.SEARCH_CONFIG_FILE
            cfg_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = cfg_file.with_suffix(cfg_file.suffix + ".tmp_stratum")
            tmp.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
            os.replace(tmp, cfg_file)
            return self.get_public_config(include_base_url=True)

    def _create_edge_weights_table(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS edge_weights (
                src TEXT NOT NULL,
                dst TEXT NOT NULL,
                semantic_score REAL NOT NULL DEFAULT 0.0,
                structural_density REAL NOT NULL DEFAULT 0.0,
                co_access_count REAL NOT NULL DEFAULT 0.0,
                last_activated REAL NOT NULL DEFAULT 0.0,
                weight REAL NOT NULL DEFAULT 0.25,
                is_explicit INTEGER NOT NULL DEFAULT 1,
                updated_at REAL NOT NULL DEFAULT 0.0,
                PRIMARY KEY (src, dst)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_edge_weights_weight ON edge_weights(weight DESC)")

    def _create_v2_schema(self, conn: sqlite3.Connection) -> None:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS notes (
                rel_path TEXT PRIMARY KEY,
                mtime_ns INTEGER NOT NULL,
                size INTEGER NOT NULL,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                tags_json TEXT NOT NULL,
                summary TEXT NOT NULL,
                body TEXT NOT NULL,
                is_past INTEGER NOT NULL DEFAULT 0,
                date TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS note_vectors (
                rel_path TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                mtime_ns INTEGER NOT NULL,
                dims INTEGER NOT NULL,
                vector_json TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS note_sections (
                section_id TEXT PRIMARY KEY,
                rel_path TEXT NOT NULL,
                section_idx INTEGER NOT NULL,
                heading TEXT NOT NULL,
                start_line INTEGER NOT NULL,
                text TEXT NOT NULL,
                mtime_ns INTEGER NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_note_sections_rel ON note_sections(rel_path)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS term_aliases (
                term_norm TEXT NOT NULL,
                alias_norm TEXT NOT NULL,
                alias_display TEXT NOT NULL,
                rel_path TEXT NOT NULL,
                source TEXT NOT NULL,
                PRIMARY KEY (term_norm, alias_norm, rel_path)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_term_aliases_term ON term_aliases(term_norm)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS section_lsa (
                section_id TEXT PRIMARY KEY,
                rel_path TEXT NOT NULL,
                dims INTEGER NOT NULL,
                vec_blob BLOB NOT NULL,
                mtime_ns INTEGER NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_section_lsa_rel ON section_lsa(rel_path)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lsa_model_meta (
                key TEXT PRIMARY KEY,
                value_blob BLOB NOT NULL
            )
            """
        )
        self._create_edge_weights_table(conn)
        try:
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts
                USING fts5(rel_path UNINDEXED, title, headings, tags, summary, body, tokenize='unicode61')
                """
            )
            self._has_fts5 = True
        except sqlite3.OperationalError:
            self._has_fts5 = False
        try:
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts_trigram
                USING fts5(rel_path UNINDEXED, title, headings, tags, body, tokenize='trigram')
                """
            )
            self._has_trigram = True
        except sqlite3.OperationalError:
            self._has_trigram = False
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _connect(self) -> sqlite3.Connection:
        db_path = config.SEARCH_INDEX_FILE
        db_path_str = str(db_path)
        db_exists = db_path.is_file()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path_str, timeout=5.0)
        conn.row_factory = sqlite3.Row
        if (
            db_exists
            and db_path_str in self._schema_initialized_paths
            and self._has_fts5 is not None
            and self._has_trigram is not None
        ):
            return conn

        try:
            cur_ver = int(conn.execute("PRAGMA user_version").fetchone()[0])
        except sqlite3.Error:
            cur_ver = 0

        if cur_ver < 2:
            # Drop derived v1 tables and rebuild cleanly while preserving optional external note_vectors
            for drop_tbl in (
                "notes_fts",
                "notes_fts_trigram",
                "notes",
                "note_sections",
                "term_aliases",
                "section_lsa",
                "lsa_model_meta",
                "edge_weights",
            ):
                try:
                    conn.execute(f"DROP TABLE IF EXISTS {drop_tbl}")
                except sqlite3.Error:
                    pass
            self._create_v2_schema(conn)
            conn.commit()
            self._dirty = True
            self._lsa_needs_refit = True
            self._lsa.clear_cache()
            self._vec_cache = None
            self.hebbian.clear_cache()
        elif cur_ver < SCHEMA_VERSION:
            # Non-destructive v2 -> v3 migration: add edge_weights preserving all existing tables & vectors
            self._create_edge_weights_table(conn)
            existing_tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            self._has_fts5 = "notes_fts" in existing_tables
            self._has_trigram = "notes_fts_trigram" in existing_tables
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.commit()
            self.hebbian.clear_cache()
        else:
            existing_tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            self._has_fts5 = "notes_fts" in existing_tables
            self._has_trigram = "notes_fts_trigram" in existing_tables
            if "edge_weights" not in existing_tables:
                self._create_edge_weights_table(conn)
                conn.commit()
            if "note_sections" not in existing_tables or "term_aliases" not in existing_tables or "section_lsa" not in existing_tables:
                self._create_v2_schema(conn)
                conn.commit()
                self._dirty = True
                self._lsa_needs_refit = True

        self._schema_initialized_paths.add(db_path_str)
        return conn

    def _build_fts_stem_supplement(self, text: str) -> str:
        raw_tokens = {m.group(0).lower() for m in _FTS_TOKEN_RE.finditer(text or "")}
        extra: list[str] = []
        seen: set[str] = set()
        for tok in raw_tokens:
            stem = normalize_ko_token(tok)
            if stem and stem != tok and len(stem) >= 2 and stem not in raw_tokens and stem not in seen:
                seen.add(stem)
                extra.append(stem)
        return " ".join(extra[:400])

    def _parse_and_upsert(self, conn: sqlite3.Connection, fp: Path, rel: str, st: os.stat_result) -> None:
        raw = fp.read_text(encoding="utf-8", errors="replace")
        fm, body, _ = parse_frontmatter(raw)
        title = str(fm.get("title") or fp.stem).strip()
        stem = fp.stem
        category = config.infer_category(rel)
        tags = normalize_tags(fm, body)[:24]
        tags_text = " ".join(tags)
        is_past = 1 if rel.startswith("past/") else 0
        date_val = str(fm.get("updated") or fm.get("created") or "")[:10]
        summary = extract_summary(fm, body) or ""
        if not summary:
            for line in body.splitlines():
                s = line.strip()
                if s and not s.startswith("#"):
                    summary = s[:240]
                    break

        sections = split_markdown_sections(body, default_heading="개요")
        headings_text = " ".join(s["heading"] for s in sections if s["heading"] and s["heading"] != "개요")
        stem_sup = self._build_fts_stem_supplement(f"{title} {headings_text} {body}")
        fts_body = f"{body}\n{stem_sup}" if stem_sup else body

        aliases = extract_term_aliases(fm, body, title=title, stem=stem)
        mtime_ns = int(st.st_mtime_ns)

        conn.execute(
            """
            INSERT INTO notes(rel_path, mtime_ns, size, title, category, tags_json, summary, body, is_past, date)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(rel_path) DO UPDATE SET
                mtime_ns=excluded.mtime_ns,
                size=excluded.size,
                title=excluded.title,
                category=excluded.category,
                tags_json=excluded.tags_json,
                summary=excluded.summary,
                body=excluded.body,
                is_past=excluded.is_past,
                date=excluded.date
            """,
            (
                rel,
                mtime_ns,
                int(st.st_size),
                title,
                category,
                json.dumps(tags, ensure_ascii=False),
                summary,
                body,
                is_past,
                date_val,
            ),
        )
        if self._has_fts5:
            conn.execute("DELETE FROM notes_fts WHERE rel_path = ?", (rel,))
            conn.execute(
                "INSERT INTO notes_fts(rel_path, title, headings, tags, summary, body) VALUES(?, ?, ?, ?, ?, ?)",
                (rel, title, headings_text, tags_text, summary, fts_body),
            )
        if self._has_trigram:
            conn.execute("DELETE FROM notes_fts_trigram WHERE rel_path = ?", (rel,))
            conn.execute(
                "INSERT INTO notes_fts_trigram(rel_path, title, headings, tags, body) VALUES(?, ?, ?, ?, ?)",
                (rel, title, headings_text, tags_text, body),
            )

        conn.execute("DELETE FROM note_sections WHERE rel_path = ?", (rel,))
        conn.executemany(
            """
            INSERT INTO note_sections(section_id, rel_path, section_idx, heading, start_line, text, mtime_ns)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    f"{rel}#{s['section_idx']}",
                    rel,
                    int(s["section_idx"]),
                    str(s["heading"]),
                    int(s["start_line"]),
                    str(s["text"]),
                    mtime_ns,
                )
                for s in sections
            ],
        )

        conn.execute("DELETE FROM term_aliases WHERE rel_path = ?", (rel,))
        if aliases:
            conn.executemany(
                """
                INSERT OR REPLACE INTO term_aliases(term_norm, alias_norm, alias_display, rel_path, source)
                VALUES(?, ?, ?, ?, ?)
                """,
                [(tn, an, ad, rel, src) for tn, an, ad, src in aliases],
            )

    def _delete_note_rows(self, conn: sqlite3.Connection, rel: str) -> None:
        conn.execute("DELETE FROM notes WHERE rel_path = ?", (rel,))
        conn.execute("DELETE FROM note_vectors WHERE rel_path = ?", (rel,))
        conn.execute("DELETE FROM note_sections WHERE rel_path = ?", (rel,))
        conn.execute("DELETE FROM term_aliases WHERE rel_path = ?", (rel,))
        conn.execute("DELETE FROM section_lsa WHERE rel_path = ?", (rel,))
        if self._has_fts5:
            conn.execute("DELETE FROM notes_fts WHERE rel_path = ?", (rel,))
        if self._has_trigram:
            conn.execute("DELETE FROM notes_fts_trigram WHERE rel_path = ?", (rel,))

    def sync_vault(self, include_past: bool = True, *, force_refit_lsa: bool = False) -> dict[str, int]:
        updated_rels: list[str] = []
        removed = 0
        with self._lock:
            db_path_str = str(config.SEARCH_INDEX_FILE)
            conn = self._connect()
            try:
                existing = {
                    row["rel_path"]: (int(row["mtime_ns"]), int(row["size"]))
                    for row in conn.execute("SELECT rel_path, mtime_ns, size FROM notes").fetchall()
                }
                seen: set[str] = set()
                for fp in self.vault.iter_vault_files(include_past=include_past, markdown_only=True):
                    rel = config.to_rel_posix(fp)
                    seen.add(rel)
                    try:
                        st = fp.stat()
                    except OSError:
                        continue
                    prev = existing.get(rel)
                    if prev is not None and prev[0] == int(st.st_mtime_ns) and prev[1] == int(st.st_size):
                        continue
                    try:
                        self._parse_and_upsert(conn, fp, rel, st)
                        updated_rels.append(rel)
                    except OSError:
                        continue

                for rel in list(existing.keys()):
                    if not include_past and rel.startswith("past/"):
                        continue
                    if rel not in seen:
                        self._delete_note_rows(conn, rel)
                        removed += 1

                total_notes = int(conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0])
                has_model = self._lsa.has_model(conn)
                changed_count = len(updated_rels) + removed
                need_full_refit = (
                    force_refit_lsa
                    or self._lsa_needs_refit
                    or (not has_model and total_notes >= 6)
                    or (has_model and changed_count >= max(1, int(total_notes * 0.10)) and total_notes >= 6)
                )
                if need_full_refit:
                    self._lsa.fit_and_persist(conn, db_path_str)
                    self._lsa_needs_refit = False
                elif updated_rels and has_model:
                    refit_flag = False
                    for rel in updated_rels:
                        if self._lsa.fold_in_note(conn, db_path_str, rel):
                            refit_flag = True
                    if refit_flag:
                        self._lsa.fit_and_persist(conn, db_path_str)
                        self._lsa_needs_refit = False
                elif removed > 0:
                    self._lsa.clear_cache()

                try:
                    self.hebbian.sync_explicit_edges(conn)
                except Exception:
                    pass

                conn.commit()
                self._dirty = False
                self._synced_include_past = bool(include_past)
                self._synced_db_path = db_path_str
                if updated_rels or removed > 0:
                    self._vec_cache = None
            finally:
                conn.close()
        return {"updated": len(updated_rels), "removed": removed}

    def sync_note(self, rel_path: str) -> None:
        norm = (rel_path or "").replace("\\", "/").lstrip("/")
        if not norm or not norm.lower().endswith(".md"):
            return
        with self._lock:
            db_path_str = str(config.SEARCH_INDEX_FILE)
            conn = self._connect()
            try:
                try:
                    fp = config.resolve_vault_path(norm, must_exist=True, allowed_extensions={".md"})
                    st = fp.stat()
                    rel = config.to_rel_posix(fp)
                    self._parse_and_upsert(conn, fp, rel, st)
                    # O(1) incremental folding-in without blocking save on full SVD
                    if self._lsa.has_model(conn):
                        if self._lsa.fold_in_note(conn, db_path_str, rel):
                            self._lsa_needs_refit = True
                except (FileNotFoundError, PermissionError, ValueError, OSError):
                    self._delete_note_rows(conn, norm)
                    self._lsa.clear_cache()
                conn.commit()
                self._vec_cache = None
            finally:
                conn.close()

    def stats(self) -> dict[str, Any]:
        db_path = config.SEARCH_INDEX_FILE
        if not db_path.is_file():
            return {
                "indexed_notes": 0,
                "embedded_notes": 0,
                "fts5_enabled": self._has_fts5 is not False,
                "trigram_enabled": self._has_trigram is not False,
                "lsa_sections": 0,
                "alias_count": 0,
            }
        try:
            with self._lock:
                conn = self._connect()
                try:
                    indexed = int(conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0])
                    embedded = int(conn.execute("SELECT COUNT(*) FROM note_vectors").fetchone()[0])
                    lsa_sections = int(conn.execute("SELECT COUNT(*) FROM section_lsa").fetchone()[0])
                    alias_count = int(conn.execute("SELECT COUNT(*) FROM term_aliases").fetchone()[0])
                    return {
                        "indexed_notes": indexed,
                        "embedded_notes": embedded,
                        "fts5_enabled": bool(self._has_fts5),
                        "trigram_enabled": bool(self._has_trigram),
                        "lsa_sections": lsa_sections,
                        "alias_count": alias_count,
                    }
                finally:
                    conn.close()
        except Exception:
            return {
                "indexed_notes": 0,
                "embedded_notes": 0,
                "fts5_enabled": False,
                "trigram_enabled": False,
                "lsa_sections": 0,
                "alias_count": 0,
            }

    def _embed_missing_notes(self, cfg: dict[str, Any], limit: int | None = None) -> dict[str, int]:
        provider = str(cfg.get("provider") or "fts5")
        model = str(cfg.get("model") or "")
        if provider == "fts5":
            return {"embedded": 0, "errors": 0}

        embedded = 0
        errors = 0
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT n.rel_path, n.mtime_ns, n.title, n.tags_json, n.body
                    FROM notes n
                    LEFT JOIN note_vectors v
                      ON v.rel_path = n.rel_path
                     AND v.provider = ?
                     AND v.model = ?
                     AND v.mtime_ns = n.mtime_ns
                    WHERE v.rel_path IS NULL
                    ORDER BY n.is_past ASC, n.mtime_ns DESC
                    """,
                    (provider, model),
                ).fetchall()
            finally:
                conn.close()

        targets = rows[:limit] if limit is not None else rows
        batch_size = 16
        for start in range(0, len(targets), batch_size):
            batch = targets[start : start + batch_size]
            texts: list[str] = []
            for row in batch:
                try:
                    tags = " ".join(json.loads(row["tags_json"] or "[]"))
                except Exception:
                    tags = ""
                texts.append(f"{row['title']}\n{tags}\n{row['body']}")
            try:
                vecs = _request_embeddings_batch(texts, cfg, timeout=12.0)
            except Exception as exc:
                errors += len(batch)
                self._last_error = str(exc)
                if embedded == 0:
                    break
                continue
            upsert_rows = [
                (
                    str(row["rel_path"]),
                    provider,
                    model,
                    int(row["mtime_ns"]),
                    len(vec),
                    json.dumps(vec),
                )
                for row, vec in zip(batch, vecs)
            ]
            with self._lock:
                conn = self._connect()
                try:
                    conn.executemany(
                        """
                        INSERT INTO note_vectors(rel_path, provider, model, mtime_ns, dims, vector_json)
                        VALUES(?, ?, ?, ?, ?, ?)
                        ON CONFLICT(rel_path) DO UPDATE SET
                            provider=excluded.provider,
                            model=excluded.model,
                            mtime_ns=excluded.mtime_ns,
                            dims=excluded.dims,
                            vector_json=excluded.vector_json
                        """,
                        upsert_rows,
                    )
                    conn.commit()
                    embedded += len(upsert_rows)
                    self._vec_cache = None
                finally:
                    conn.close()
        return {"embedded": embedded, "errors": errors}

    def reindex(self, *, embed: bool = False) -> dict[str, Any]:
        db_path = config.SEARCH_INDEX_FILE
        sync_res = self.sync_vault(include_past=True, force_refit_lsa=True)
        embed_res = {"embedded": 0, "errors": 0}
        cfg = self.get_config()
        if embed and cfg["provider"] != "fts5":
            embed_res = self._embed_missing_notes(cfg, limit=None)
        return {
            "ok": True,
            "index_file": str(db_path),
            "updated": sync_res["updated"],
            "removed": sync_res["removed"],
            "embedded": embed_res["embedded"],
            "embed_errors": embed_res["errors"],
            "stats": self.stats(),
        }

    def _expand_query_aliases(self, conn: sqlite3.Connection, query: str, tokens: list[str]) -> list[str]:
        candidates: list[str] = []
        seen_c: set[str] = set()

        def _add_cand(raw: str) -> None:
            k = normalize_alias_key(raw)
            if len(k) >= 2 and k not in seen_c:
                seen_c.add(k)
                candidates.append(k)

        full_norm = normalize_alias_key(query)
        _add_cand(full_norm)
        words = [w for w in (query or "").split() if w.strip()]
        for i in range(len(words) - 1):
            _add_cand(f"{words[i]} {words[i + 1]}")
        for tok in tokens:
            _add_cand(tok)

        if not candidates:
            return []

        placeholders = ", ".join("?" for _ in candidates[:24])
        try:
            rows = conn.execute(
                f"SELECT term_norm, alias_norm, alias_display, source FROM term_aliases WHERE term_norm IN ({placeholders})",
                candidates[:24],
            ).fetchall()
        except sqlite3.Error:
            return []

        if not rows:
            return []

        q_low = (query or "").lower()
        scored: dict[str, tuple[int, int, str]] = {}
        for r in rows:
            disp = str(r["alias_display"] or "").strip()
            al_norm = str(r["alias_norm"] or "")
            term_norm = str(r["term_norm"] or "")
            src = str(r["source"] or "gloss")
            if not disp or al_norm in q_low or disp.lower() in q_low:
                continue
            exact_rank = 0 if term_norm == full_norm else 1
            src_rank = _ALIAS_SOURCE_PRIORITY.get(src, 3)
            prev = scored.get(al_norm)
            cand_key = (exact_rank, src_rank, disp)
            if prev is None or cand_key < prev:
                scored[al_norm] = cand_key

        ordered = sorted(scored.values(), key=lambda x: (x[0], x[1], len(x[2])))
        return [disp for _, _, disp in ordered[:4]]

    def _search_bm25f(
        self,
        conn: sqlite3.Connection,
        query: str,
        tokens: list[str],
        category: str,
        limit: int,
        include_past: bool,
    ) -> list[tuple[str, float, sqlite3.Row]]:
        if not self._has_fts5:
            return []
        fts_query = _build_fts_query(tokens)
        if not fts_query:
            return []
        params: list[Any] = [fts_query]
        where: list[str] = []
        if not include_past:
            where.append("n.is_past = 0")
        if category:
            where.append("n.category = ?")
            params.append(category)
        where_sql = ("AND " + " AND ".join(where)) if where else ""
        params.append(max(20, limit))
        try:
            rows = conn.execute(
                f"""
                SELECT n.*, -bm25(notes_fts, 0.0, 10.0, 6.0, 5.0, 3.0, 1.0) AS rank_score
                FROM notes_fts
                JOIN notes n ON n.rel_path = notes_fts.rel_path
                WHERE notes_fts MATCH ? {where_sql}
                ORDER BY rank_score DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        except sqlite3.OperationalError:
            return []

        q_low = (query or "").strip().lower()
        scored: list[tuple[str, float, sqlite3.Row]] = []
        for row in rows:
            sc = max(0.01, float(row["rank_score"] or 0.0))
            title_low = str(row["title"] or "").lower()
            if q_low and q_low in title_low:
                sc *= 1.5
            scored.append((str(row["rel_path"]), sc, row))
        scored.sort(key=lambda x: -x[1])
        return scored

    def _search_trigram(
        self,
        conn: sqlite3.Connection,
        terms: list[str],
        category: str,
        limit: int,
        include_past: bool,
    ) -> list[tuple[str, float, sqlite3.Row]]:
        if not self._has_trigram:
            return []
        tri_query = _build_trigram_query(terms)
        if not tri_query:
            return []
        params: list[Any] = [tri_query]
        where: list[str] = []
        if not include_past:
            where.append("n.is_past = 0")
        if category:
            where.append("n.category = ?")
            params.append(category)
        where_sql = ("AND " + " AND ".join(where)) if where else ""
        params.append(max(20, limit))
        try:
            rows = conn.execute(
                f"""
                SELECT n.*, -bm25(notes_fts_trigram, 0.0, 8.0, 5.0, 4.0, 1.0) AS rank_score
                FROM notes_fts_trigram
                JOIN notes n ON n.rel_path = notes_fts_trigram.rel_path
                WHERE notes_fts_trigram MATCH ? {where_sql}
                ORDER BY rank_score DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        except sqlite3.OperationalError:
            return []
        return [(str(r["rel_path"]), max(0.01, float(r["rank_score"] or 0.0)), r) for r in rows]

    def _search_like_fallback(
        self,
        conn: sqlite3.Connection,
        query: str,
        tokens: list[str],
        category: str,
        limit: int,
        include_past: bool,
    ) -> list[tuple[str, float, sqlite3.Row]]:
        q_low = (query or "").strip().lower()
        terms: list[str] = []
        for t in [q_low] + [x.lower() for x in tokens if len(x) >= 2]:
            if t and t not in terms:
                terms.append(t)
        if not terms:
            return []
        like_clauses: list[str] = []
        like_params: list[Any] = []
        for term in terms[:6]:
            pat = f"%{term}%"
            like_clauses.append(
                "(LOWER(title) LIKE ? OR LOWER(rel_path) LIKE ? OR LOWER(body) LIKE ? OR LOWER(tags_json) LIKE ?)"
            )
            like_params.extend([pat, pat, pat, pat])
        conds = [f"({' OR '.join(like_clauses)})"]
        if not include_past:
            conds.append("is_past = 0")
        if category:
            conds.append("category = ?")
            like_params.append(category)
        like_params.append(max(40, limit))
        rows = conn.execute(
            f"SELECT * FROM notes WHERE {' AND '.join(conds)} LIMIT ?",
            like_params,
        ).fetchall()
        out: list[tuple[str, float, sqlite3.Row]] = []
        for row in rows:
            title_low = str(row["title"] or "").lower()
            path_low = str(row["rel_path"] or "").lower()
            body_low = str(row["body"] or "").lower()
            sc = 0.0
            if q_low and q_low in title_low:
                sc += 12.0
            if q_low and q_low in path_low:
                sc += 5.0
            if q_low and q_low in body_low:
                sc += 4.0 + min(6.0, body_low.count(q_low) * 0.8)
            for tok in terms:
                if tok in title_low:
                    sc += 3.0
                if tok in body_low:
                    sc += 1.0
            if sc > 0.0:
                out.append((str(row["rel_path"]), sc, row))
        out.sort(key=lambda x: -x[1])
        return out

    def _resolve_best_section(
        self,
        conn: sqlite3.Connection,
        rel_path: str,
        query: str,
        tokens: list[str],
        body: str,
        *,
        preferred_section_id: str = "",
    ) -> tuple[str, str, int]:
        """Return (matched_section_heading, snippet, 1-indexed_line)."""
        if preferred_section_id:
            try:
                sec = conn.execute(
                    "SELECT heading, start_line, text FROM note_sections WHERE section_id = ?",
                    (preferred_section_id,),
                ).fetchone()
                if sec is not None:
                    sec_heading = str(sec["heading"] or "개요")
                    sec_start = int(sec["start_line"] or 1)
                    sec_text = str(sec["text"] or "")
                    # First check if a literal token appears inside the LSA-winning section
                    snippet, line_no = _extract_snippet(
                        query,
                        tokens,
                        sec_text,
                        start_line_offset=sec_start if sec_heading != "개요" else sec_start - 1,
                    )
                    if not snippet:
                        snippet = sec_heading[:200]
                        line_no = sec_start
                    return sec_heading, snippet, line_no
            except sqlite3.Error:
                pass

        # Otherwise scan sections to find the exact heading/line with the strongest keyword overlap
        q_low = (query or "").strip().lower()
        tok_low = [t.lower() for t in tokens if t and len(t) >= 2]
        try:
            secs = conn.execute(
                "SELECT heading, start_line, text FROM note_sections WHERE rel_path = ? ORDER BY section_idx",
                (rel_path,),
            ).fetchall()
        except sqlite3.Error:
            secs = []

        if secs:
            best_score = -1
            best_sec: sqlite3.Row | None = None
            for s in secs:
                h_low = str(s["heading"] or "").lower()
                t_low = str(s["text"] or "").lower()
                sc = 0
                if q_low and q_low in h_low:
                    sc += 10
                if q_low and q_low in t_low:
                    sc += 6
                for tok in tok_low:
                    if tok in h_low:
                        sc += 4
                    if tok in t_low:
                        sc += 2
                if sc > best_score:
                    best_score = sc
                    best_sec = s
            if best_sec is not None and best_score > 0:
                sec_heading = str(best_sec["heading"] or "개요")
                sec_start = int(best_sec["start_line"] or 1)
                sec_text = str(best_sec["text"] or "")
                offset = sec_start if sec_heading != "개요" else sec_start - 1
                snippet, line_no = _extract_snippet(query, tokens, sec_text, start_line_offset=offset)
                # If the heading itself matched and no body line matched, point directly to the heading line
                if line_no == offset and sec_heading != "개요":
                    line_no = sec_start
                    snippet = sec_heading[:260]
                elif sec_heading != "개요" and (
                    (q_low and q_low in sec_heading.lower()) or any(t in sec_heading.lower() for t in tok_low)
                ):
                    if not (
                        (q_low and q_low in snippet.lower()) or any(t in snippet.lower() for t in tok_low)
                    ):
                        line_no = sec_start
                        snippet = sec_heading[:260]
                return sec_heading, snippet, line_no

        snippet, match_line = _extract_snippet(query, tokens, body)
        return (f"Line {match_line}" if match_line else "파일명"), snippet, match_line

    def _row_to_item(
        self,
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        query: str,
        tokens: list[str],
        *,
        score: float = 0.0,
        preferred_section_id: str = "",
        default_section: str = "",
    ) -> dict[str, Any]:
        rel = str(row["rel_path"])
        body = str(row["body"] or "")
        sec_heading, snippet, match_line = self._resolve_best_section(
            conn,
            rel,
            query,
            tokens,
            body,
            preferred_section_id=preferred_section_id,
        )
        if default_section and not preferred_section_id and sec_heading in ("파일명", "개요") and not snippet:
            sec_heading = default_section
        try:
            tags = [str(t) for t in json.loads(row["tags_json"] or "[]")][:6]
        except Exception:
            tags = []
        return {
            "path": rel,
            "title": str(row["title"]),
            "category": str(row["category"]),
            "tags": tags,
            "summary": snippet or str(row["summary"] or ""),
            "matched_section": sec_heading,
            "matched_chunk": snippet or str(row["summary"] or ""),
            "score": round(float(score), 4),
            "similarity": 0.0,
            "rrf_score": 0.0,
            "graph_boosted": False,
            "line": match_line,
            "date": str(row["date"] or ""),
        }

    def _tier1_static_vector_search(
        self,
        conn: sqlite3.Connection,
        query: str,
        allowed_paths: set[str] | None,
        top_k: int,
    ) -> list[tuple[str, float]] | None:
        """Reserved Tier-1 hook for optional lightweight static embeddings (e.g., Model2Vec)."""
        return None

    def _load_cached_vectors(self, conn: sqlite3.Connection, provider: str, model: str) -> tuple[list[str], Any]:
        db_str = str(config.SEARCH_INDEX_FILE)
        meta_row = conn.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(MAX(mtime_ns), 0) AS max_m FROM note_vectors WHERE provider = ? AND model = ?",
            (provider, model),
        ).fetchone()
        cnt = int(meta_row["cnt"]) if meta_row is not None else 0
        max_m = int(meta_row["max_m"]) if meta_row is not None else 0

        if self._vec_cache is not None:
            c_db, c_prov, c_mod, c_cnt, c_max, c_paths, c_mat = self._vec_cache
            if (c_db, c_prov, c_mod, c_cnt, c_max) == (db_str, provider, model, cnt, max_m):
                return c_paths, c_mat

        rows = conn.execute(
            "SELECT rel_path, vector_json FROM note_vectors WHERE provider = ? AND model = ?",
            (provider, model),
        ).fetchall()
        paths: list[str] = []
        raw_vecs: list[list[float]] = []
        for row in rows:
            try:
                vec = [float(x) for x in json.loads(row["vector_json"])]
            except Exception:
                continue
            if vec:
                paths.append(str(row["rel_path"]))
                raw_vecs.append(vec)

        mat: Any = None
        if raw_vecs:
            dim = len(raw_vecs[0])
            try:
                import numpy as np

                aligned_paths: list[str] = []
                aligned_vecs: list[list[float]] = []
                for p, v in zip(paths, raw_vecs):
                    if len(v) == dim:
                        aligned_paths.append(p)
                        aligned_vecs.append(v)
                arr = np.asarray(aligned_vecs, dtype=np.float32)
                norms = np.linalg.norm(arr, axis=1, keepdims=True)
                norms[norms == 0.0] = 1.0
                paths = aligned_paths
                mat = arr / norms
            except Exception:
                normed: list[list[float]] = []
                for v in raw_vecs:
                    n = math.sqrt(sum(x * x for x in v))
                    normed.append([x / n for x in v] if n > 0 else v)
                mat = normed
        self._vec_cache = (db_str, provider, model, cnt, max_m, paths, mat)
        return paths, mat

    def _score_vectors(self, q_vec: list[float], paths: list[str], mat: Any) -> list[tuple[str, float]]:
        if not paths or mat is None or not q_vec:
            return []
        try:
            import numpy as np

            if isinstance(mat, np.ndarray) and mat.shape[1] == len(q_vec):
                q_arr = np.asarray(q_vec, dtype=np.float32)
                q_norm = float(np.linalg.norm(q_arr))
                if q_norm <= 0.0:
                    return []
                scores = mat @ (q_arr / q_norm)
                return [(paths[i], float(scores[i])) for i in range(len(paths)) if float(scores[i]) > 0.0]
        except Exception:
            pass
        qn = math.sqrt(sum(x * x for x in q_vec))
        if qn <= 0.0:
            return []
        q_unit = [x / qn for x in q_vec]
        sims: list[tuple[str, float]] = []
        for p, v in zip(paths, mat):
            if len(v) != len(q_unit):
                continue
            sim = sum(x * y for x, y in zip(q_unit, v))
            if sim > 0.0:
                sims.append((p, sim))
        return sims

    def _vector_search(
        self,
        conn: sqlite3.Connection,
        query: str,
        cfg: dict[str, Any],
        category: str,
        include_past: bool,
    ) -> list[tuple[str, float]]:
        q_vec = _request_embedding(query, cfg, timeout=4.0)
        provider = str(cfg.get("provider") or "")
        model = str(cfg.get("model") or "")
        paths, mat = self._load_cached_vectors(conn, provider, model)
        if not paths:
            return []
        raw_sims = self._score_vectors(q_vec, paths, mat)
        if not include_past or category:
            where = []
            params: list[Any] = []
            if not include_past:
                where.append("is_past = 0")
            if category:
                where.append("category = ?")
                params.append(category)
            allowed = {
                str(r["rel_path"])
                for r in conn.execute(f"SELECT rel_path FROM notes WHERE {' AND '.join(where)}", params).fetchall()
            }
            raw_sims = [(rel, sim) for rel, sim in raw_sims if rel in allowed]
        raw_sims.sort(key=lambda x: -x[1])
        return raw_sims

    def _attach_1hop_neighbors(self, items: list[dict[str, Any]]) -> None:
        if not items or self.vault._link_index_dirty:
            return
        outbound = self.vault._outbound_by_path
        inbound = self.vault._inbound_by_path
        meta_map = self.vault._note_meta_by_path
        for it in items:
            rel = it.get("path", "")
            seen: set[str] = {rel}
            neighbors: list[dict[str, str]] = []
            for lk in outbound.get(rel, []):
                dst = lk.get("resolved_path")
                if dst and dst not in seen and dst in meta_map:
                    seen.add(dst)
                    neighbors.append({"path": dst, "title": meta_map[dst]["title"], "direction": "out"})
                    if len(neighbors) >= 3:
                        break
            if len(neighbors) < 3:
                for bk in inbound.get(rel, []):
                    src = bk.get("source_path")
                    if src and src not in seen and src in meta_map:
                        seen.add(src)
                        neighbors.append({"path": src, "title": meta_map[src]["title"], "direction": "in"})
                        if len(neighbors) >= 3:
                            break
            if neighbors and "related_notes" not in it:
                it["related_notes"] = neighbors

    def _get_allowed_paths(self, conn: sqlite3.Connection, category: str, include_past: bool) -> set[str] | None:
        if include_past and not category:
            return None
        where: list[str] = []
        params: list[Any] = []
        if not include_past:
            where.append("is_past = 0")
        if category:
            where.append("category = ?")
            params.append(category)
        return {
            str(r["rel_path"])
            for r in conn.execute(f"SELECT rel_path FROM notes WHERE {' AND '.join(where)}", params).fetchall()
        }

    def search(
        self,
        query: str,
        mode: str = "hybrid",
        category: str = "",
        top_k: int = 20,
        use_graph: bool = True,
        include_past: bool = False,
    ) -> dict[str, Any]:
        q = (query or "").strip()
        if not q:
            return {"mode": mode, "query": "", "results": [], "bridge_paths": []}

        safe_k = max(1, min(int(top_k or 20), 50))
        cat_filter = "" if category in ("", "전체", "All") else category
        db_path_str = str(config.SEARCH_INDEX_FILE)
        needs_sync = (
            self._dirty
            or (include_past and not self._synced_include_past)
            or self._synced_db_path != db_path_str
            or not config.SEARCH_INDEX_FILE.is_file()
        )
        if needs_sync:
            self.sync_vault(include_past=include_past)
        cfg = self.get_config()

        with self._lock:
            conn = self._connect()
            try:
                base_tokens = expand_query_tokens(q)
                alias_terms = self._expand_query_aliases(conn, q, base_tokens)
                expanded_tokens = list(base_tokens)
                for al in alias_terms:
                    for t in expand_query_tokens(al):
                        if t not in expanded_tokens:
                            expanded_tokens.append(t)

                # Trigram terms require length >= 3
                tri_terms: list[str] = []
                if len(q) >= 3:
                    tri_terms.append(q)
                q_nospace = re.sub(r"\s+", "", q)
                if len(q_nospace) >= 3 and q_nospace != q:
                    tri_terms.append(q_nospace)
                for tok in expanded_tokens:
                    if len(tok) >= 3 and tok not in tri_terms:
                        tri_terms.append(tok)
                for al in alias_terms:
                    if len(al) >= 3 and al not in tri_terms:
                        tri_terms.append(al)

                fetch_k = max(30, safe_k * 2)
                bm25_hits = self._search_bm25f(conn, q, expanded_tokens, cat_filter, fetch_k, include_past)
                tri_hits = self._search_trigram(conn, tri_terms, cat_filter, fetch_k, include_past)
                lex_paths = {rel for rel, _, _ in bm25_hits} | {rel for rel, _, _ in tri_hits}
                like_hits: list[tuple[str, float, sqlite3.Row]] = []
                if (not self._has_fts5) or len(lex_paths) < min(safe_k, 3):
                    like_hits = self._search_like_fallback(conn, q, expanded_tokens, cat_filter, fetch_k, include_past)

                row_map: dict[str, sqlite3.Row] = {}
                raw_score_map: dict[str, float] = {}
                for rel, sc, row in bm25_hits:
                    row_map[rel] = row
                    raw_score_map[rel] = max(raw_score_map.get(rel, 0.0), sc)
                for rel, sc, row in tri_hits:
                    row_map.setdefault(rel, row)
                    raw_score_map[rel] = max(raw_score_map.get(rel, 0.0), sc)
                for rel, sc, row in like_hits:
                    row_map.setdefault(rel, row)
                    raw_score_map[rel] = max(raw_score_map.get(rel, 0.0), sc)

                rrf_k = 60.0

                def _fuse(signals: list[tuple[float, list[str]]]) -> dict[str, float]:
                    acc: dict[str, float] = {}
                    for weight, ranked_paths in signals:
                        if weight <= 0.0:
                            continue
                        for rank, rel in enumerate(ranked_paths, start=1):
                            acc[rel] = acc.get(rel, 0.0) + weight / (rrf_k + rank)
                    return acc

                if mode == "text":
                    text_rrf = _fuse(
                        [
                            (1.0, [r for r, _, _ in bm25_hits]),
                            (0.7, [r for r, _, _ in tri_hits]),
                            (0.5, [r for r, _, _ in like_hits]),
                        ]
                    )
                    ranked_text = sorted(text_rrf.items(), key=lambda x: -x[1])[:safe_k]
                    items: list[dict[str, Any]] = []
                    for rel, rrf in ranked_text:
                        row = row_map.get(rel)
                        if row is None:
                            continue
                        it = self._row_to_item(
                            conn,
                            row,
                            q,
                            expanded_tokens,
                            score=raw_score_map.get(rel, rrf),
                        )
                        it["rrf_score"] = round(rrf, 5)
                        items.append(it)
                    self._attach_1hop_neighbors(items)
                    engine = "SQLite FTS5 BM25 + Trigram" if self._has_fts5 else "SQLite Text Search"
                    return {
                        "mode": "text",
                        "engine": engine,
                        "query": q,
                        "results": items,
                        "bridge_paths": [],
                    }

                # Hybrid mode: 4-Signal Zero-Model RRF (+ optional Tier 1 / Tier 2 neural fusion)
                allowed_paths = self._get_allowed_paths(conn, cat_filter, include_past)
                expanded_query_text = " ".join([q] + alias_terms)

                # Signal 3: Section LSA
                lsa_hits = self._lsa.search_sections(
                    conn,
                    db_path_str,
                    expanded_query_text,
                    allowed_paths=allowed_paths,
                    top_k=max(50, safe_k * 2),
                )
                lsa_sim_map: dict[str, float] = {}
                lsa_sec_map: dict[str, str] = {}
                for rel, sim, sec_id in lsa_hits:
                    lsa_sim_map[rel] = sim
                    lsa_sec_map[rel] = sec_id

                # Reserved Tier-1 optional static embedding signal
                tier1_hits = self._tier1_static_vector_search(conn, expanded_query_text, allowed_paths, max(50, safe_k * 2))

                # Signal 5 (optional): External Neural Embeddings (Ollama / OpenAI-compatible)
                vec_hits: list[tuple[str, float]] = []
                vec_sim_map: dict[str, float] = {}
                fallback_reason = ""
                has_external = cfg["provider"] in ("ollama", "openai-compatible")
                if has_external:
                    try:
                        vec_hits = self._vector_search(conn, q, cfg, cat_filter, include_past)
                        vec_sim_map = {rel: sim for rel, sim in vec_hits}
                    except Exception as exc:
                        fallback_reason = str(exc)
                        has_external = False

                base_signals: list[tuple[float, list[str]]] = [
                    (1.0, [r for r, _, _ in bm25_hits]),
                    (0.7, [r for r, _, _ in tri_hits]),
                    (0.5, [r for r, _, _ in like_hits]),
                    (1.2, [r for r, _, _ in lsa_hits]),
                ]
                if tier1_hits:
                    base_signals.append((1.1, [r for r, _ in tier1_hits]))
                if has_external and vec_hits:
                    base_signals.append((1.5, [r for r, _ in vec_hits[: max(50, safe_k * 2)]]))

                base_rrf = _fuse(base_signals)
                base_ordered = sorted(base_rrf.items(), key=lambda x: -x[1])
                base_rank_map = {rel: idx for idx, (rel, _) in enumerate(base_ordered, start=1)}

                # Signal 4: Weighted 2-Hop Graph PPR
                ppr_hits: list[tuple[str, float]] = []
                bridge_by_target: dict[str, dict[str, Any]] = {}
                if use_graph and base_ordered:
                    try:
                        self.vault.ensure_link_index()
                        seed_scores = {rel: sc for rel, sc in base_ordered[:8]}
                        syn_map = self.hebbian.get_edge_weights_map(conn, explicit_only=True)
                        ew = {k: float(v["weight"]) for k, v in syn_map.items()} if syn_map else None
                        ppr_hits, bridge_by_target = compute_graph_ppr(
                            seed_scores,
                            self.vault.get_outbound_map(),
                            self.vault.get_inbound_map(),
                            self.vault.get_note_meta_map(),
                            allowed_paths=allowed_paths,
                            edge_weights=ew,
                            alpha=0.55,
                            iterations=4,
                            max_seeds=8,
                            max_results=max(40, safe_k * 2),
                        )
                    except Exception:
                        ppr_hits = []
                        bridge_by_target = {}

                all_signals = list(base_signals)
                if ppr_hits:
                    all_signals.append((0.8, [r for r, _ in ppr_hits]))

                final_rrf = _fuse(all_signals)
                final_ordered = sorted(final_rrf.items(), key=lambda x: -x[1])[:safe_k]

                # Ensure rows exist for docs surfaced purely via LSA / PPR / External vectors
                missing_rels = [rel for rel, _ in final_ordered if rel not in row_map]
                if missing_rels:
                    placeholders = ", ".join("?" for _ in missing_rels)
                    for row in conn.execute(
                        f"SELECT * FROM notes WHERE rel_path IN ({placeholders})",
                        missing_rels,
                    ).fetchall():
                        row_map[str(row["rel_path"])] = row

                merged: list[dict[str, Any]] = []
                bridge_paths: list[dict[str, Any]] = []
                seen_bridges: set[tuple[str, ...]] = set()
                for final_rank, (rel, rrf) in enumerate(final_ordered, start=1):
                    row = row_map.get(rel)
                    if row is None:
                        continue
                    pref_sec = lsa_sec_map.get(rel, "")
                    default_sec = "의미 유사도" if rel in vec_sim_map else ("그래프 연결" if rel in bridge_by_target else "")
                    it = self._row_to_item(
                        conn,
                        row,
                        q,
                        expanded_tokens,
                        score=raw_score_map.get(rel, 0.0),
                        preferred_section_id=pref_sec,
                        default_section=default_sec,
                    )
                    it["rrf_score"] = round(rrf, 5)
                    sim_val = vec_sim_map.get(rel) if rel in vec_sim_map else lsa_sim_map.get(rel, 0.0)
                    it["similarity"] = round(max(0.0, float(sim_val or 0.0)), 4)
                    prev_rank = base_rank_map.get(rel)
                    in_ppr = rel in bridge_by_target
                    it["graph_boosted"] = bool(
                        use_graph
                        and in_ppr
                        and (prev_rank is None or final_rank < prev_rank)
                    )
                    if use_graph and in_ppr:
                        bp = bridge_by_target[rel]
                        bp_key = tuple(bp.get("nodes", []))
                        if bp_key and bp_key not in seen_bridges and len(bridge_paths) < 4:
                            seen_bridges.add(bp_key)
                            bridge_paths.append(bp)
                    merged.append(it)

                self._attach_1hop_neighbors(merged)

                if fallback_reason:
                    parts = ["SQLite FTS5"]
                    if lsa_hits:
                        parts.append("LSA")
                    if ppr_hits:
                        parts.append("Graph")
                    engine = " + ".join(parts) + " RRF (Zero-Model Fallback)"
                    return {
                        "mode": "text",
                        "engine": engine,
                        "query": q,
                        "results": merged,
                        "bridge_paths": bridge_paths,
                        "fallback_reason": fallback_reason,
                    }

                if has_external:
                    engine = f"SQLite FTS5 + LSA + {cfg['provider']} ({cfg['model']}) RRF"
                else:
                    parts = ["SQLite FTS5"]
                    if lsa_hits or self._lsa.has_model(conn):
                        parts.append("LSA")
                    if use_graph:
                        parts.append("Graph")
                    engine = " + ".join(parts) + " RRF (Zero-Model)"

                return {
                    "mode": "hybrid",
                    "engine": engine,
                    "query": q,
                    "results": merged,
                    "bridge_paths": bridge_paths,
                }
            finally:
                conn.close()

    def get_related_by_lsa(self, rel_path: str, top_k: int = 8) -> list[tuple[float, str]] | None:
        """Compute related notes using cached document-level mean Section LSA vectors."""
        db_path = config.SEARCH_INDEX_FILE
        if not db_path.is_file():
            return None
        with self._lock:
            conn = self._connect()
            try:
                return self._lsa.get_related_docs(conn, str(db_path), rel_path, top_k=top_k)
            finally:
                conn.close()

    def get_related_by_vectors(self, rel_path: str, top_k: int = 8) -> list[tuple[float, str]] | None:
        cfg = self.get_config()
        if cfg["provider"] == "fts5":
            return None
        db_path = config.SEARCH_INDEX_FILE
        if not db_path.is_file():
            return None
        with self._lock:
            conn = self._connect()
            try:
                paths, mat = self._load_cached_vectors(conn, str(cfg["provider"]), str(cfg["model"]))
            finally:
                conn.close()
        if rel_path not in paths or mat is None:
            return None
        idx = paths.index(rel_path)
        target = mat[idx]
        try:
            import numpy as np

            if isinstance(mat, np.ndarray):
                scores = mat @ target
                sims = [
                    (float(scores[i]), paths[i])
                    for i in range(len(paths))
                    if i != idx and float(scores[i]) > 0.0
                ]
                sims.sort(key=lambda x: -x[0])
                return sims[:top_k]
        except Exception:
            pass
        sims_py: list[tuple[float, str]] = []
        for i, other in enumerate(paths):
            if i == idx:
                continue
            ovec = mat[i]
            if len(ovec) != len(target):
                continue
            sim = sum(x * y for x, y in zip(target, ovec))
            if sim > 0.0:
                sims_py.append((sim, other))
        sims_py.sort(key=lambda x: -x[0])
        return sims_py[:top_k]
