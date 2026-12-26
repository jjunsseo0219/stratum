"""Zero-cost local AI/RAG bridge reusing an optional local rag_engine.py (STRATUM_LOG_DIR)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import config
from .search_index import SearchIndex
from .vault_service import VaultService, parse_frontmatter


class RagBridge:
    """Connects Stratum to existing EmbeddingGemma 2 / Hybrid RRF engine without polluting test vaults."""

    def __init__(self, vault: VaultService) -> None:
        self.vault = vault
        self.search_index = SearchIndex(vault)
        self._rag_module: Any = None
        self._rag_load_error: str = ""
        self._rag_lock = threading.Lock()
        self._pending_sync: dict[str, float] = {}
        self._sync_status: dict[str, Any] = {
            "mode": "real" if config.USE_REAL_RAG else "fts5",
            "rag_loaded": False,
            "syncing": False,
            "last_synced_file": "",
            "last_synced_at": "",
            "pending_count": 0,
        }
        self._sync_task: asyncio.Task[None] | None = None
        self._queue_vec_cache: tuple[str, int, int, list[str], Any] | None = None
        self._related_cache: dict[tuple[str, int, int], dict[str, Any]] = {}

    def _get_rag(self) -> Any:
        if not config.USE_REAL_RAG:
            return None
        with self._rag_lock:
            if self._rag_module is not None:
                return self._rag_module
            if self._rag_load_error:
                return None
            try:
                log_root = config.LOG_DIR.resolve()
                rag_file = (log_root / "rag_engine.py").resolve()
                try:
                    rag_file.relative_to(log_root)
                except ValueError as exc:
                    raise PermissionError("rag_engine.py symlink outside STRATUM_LOG_DIR rejected") from exc
                if not rag_file.is_file():
                    raise FileNotFoundError("rag_engine.py not found in STRATUM_LOG_DIR")
                log_dir = str(log_root)
                if log_dir not in sys.path:
                    # Append (not insert at 0) so stdlib modules can never be shadowed.
                    sys.path.append(log_dir)
                spec = importlib.util.spec_from_file_location("stratum_external_rag_engine", str(rag_file))
                if spec is None or spec.loader is None:
                    raise ImportError(f"Cannot create module spec for {rag_file}")
                rag_engine = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(rag_engine)

                self._rag_module = rag_engine
                self._sync_status["rag_loaded"] = True
                return rag_engine
            except Exception as exc:
                self._rag_load_error = str(exc)
                self._sync_status["error"] = str(exc)
                return None

    def get_sync_status(self) -> dict[str, Any]:
        st = self.search_index.stats()
        cfg = self.search_index.get_config()
        return {
            **self._sync_status,
            "pending_count": len(self._pending_sync),
            "indexed_notes": st.get("indexed_notes", 0),
            "embedded_notes": st.get("embedded_notes", 0),
            "search_provider": cfg.get("provider", "fts5"),
        }

    async def start_sync_worker(self) -> None:
        if not config.USE_REAL_RAG:
            return
        self._sync_task = asyncio.create_task(self._sync_loop())

    async def stop_sync_worker(self) -> None:
        if self._sync_task:
            self._sync_task.cancel()
            try:
                await self._sync_task
            except asyncio.CancelledError:
                pass

    def schedule_incremental_sync(self, rel_path: str) -> None:
        try:
            self.search_index.sync_note(rel_path)
            self._sync_status["last_synced_file"] = rel_path
            self._sync_status["last_synced_at"] = time.strftime("%H:%M:%S")
        except Exception:
            pass
        if not config.USE_REAL_RAG:
            return
        self._pending_sync[rel_path] = time.time() + 1.5

    async def _sync_loop(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            now = time.time()
            ready = [k for k, due in list(self._pending_sync.items()) if due <= now]
            for rel in ready:
                self._pending_sync.pop(rel, None)
                try:
                    abs_path = str(config.resolve_vault_path(rel, must_exist=True))
                except Exception:
                    continue
                self._sync_status["syncing"] = True
                try:
                    rag = await asyncio.to_thread(self._get_rag)
                    if rag and hasattr(rag, "sync_single_note"):
                        await asyncio.to_thread(rag.sync_single_note, abs_path)
                        self._sync_status["last_synced_file"] = rel
                        self._sync_status["last_synced_at"] = time.strftime("%H:%M:%S")
                except Exception as exc:
                    self._sync_status["last_error"] = str(exc)
                finally:
                    self._sync_status["syncing"] = False

    def _safe_rel(self, abs_or_rel: str) -> str:
        if not abs_or_rel:
            return ""
        try:
            p = Path(abs_or_rel).resolve()
            return p.relative_to(config.VAULT_ROOT).as_posix()
        except Exception:
            return abs_or_rel.replace("\\", "/")

    def search_notes(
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

        cat_filter = "" if category in ("", "전체", "All") else category
        safe_k = max(1, min(int(top_k or 20), 50))

        if mode == "hybrid" and config.USE_REAL_RAG:
            rag = self._get_rag()
            if rag is not None:
                try:
                    hits = rag.hybrid_search_notes(
                        q,
                        top_k=safe_k,
                        candidate_k=max(25, safe_k + 5),
                        category=cat_filter,
                        use_graph=use_graph,
                        only_valid=not include_past,
                        include_past=include_past,
                    )
                    results = []
                    for r in hits:
                        rel = self._safe_rel(r.get("path", ""))
                        results.append({
                            "path": rel,
                            "title": r.get("title", Path(rel).stem if rel else "제목 없음"),
                            "category": config.infer_category(rel),
                            "tags": r.get("tags", []),
                            "summary": (r.get("summary") or "")[:240],
                            "similarity": round(float(r.get("similarity", 0.0)), 4),
                            "rrf_score": round(float(r.get("rrf_score", 0.0)), 5),
                            "graph_boosted": bool(r.get("graph_boosted", False)),
                            "matched_section": r.get("matched_section", "개요"),
                            "matched_chunk": (r.get("matched_chunk") or "")[:360],
                            "related_notes": r.get("related_notes", []),
                            "date": r.get("date", ""),
                        })
                    bridge_paths = hits[0].get("bridge_paths", []) if hits else []
                    return {
                        "mode": "hybrid",
                        "engine": "BM25F + EmbeddingGemma 2 + Graph PPR" if use_graph else "BM25F + EmbeddingGemma 2",
                        "query": q,
                        "results": results,
                        "bridge_paths": bridge_paths,
                    }
                except Exception as exc:
                    # Graceful fallback to built-in SQLite FTS5 search
                    fallback = self.search_index.search(
                        q,
                        mode="text",
                        category=cat_filter,
                        top_k=safe_k,
                        include_past=include_past,
                    )
                    fallback["fallback_reason"] = str(exc)
                    return fallback

        return self.search_index.search(
            q,
            mode=mode,
            category=cat_filter,
            top_k=safe_k,
            use_graph=use_graph,
            include_past=include_past,
        )

    def _text_search(self, query: str, category: str, top_k: int, include_past: bool) -> dict[str, Any]:
        q_low = query.lower()
        tokens = [t for t in re.split(r"\s+", q_low) if t]
        scored: list[tuple[float, dict[str, Any]]] = []

        for fp in self.vault.iter_vault_files(include_past=include_past, markdown_only=True):
            rel = config.to_rel_posix(fp)
            cat = config.infer_category(rel)
            if category and cat != category:
                continue
            try:
                raw = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            fm, body, _ = parse_frontmatter(raw)
            title = str(fm.get("title") or fp.stem)
            hay_title = title.lower()
            hay_path = rel.lower()
            hay_body = body.lower()

            score = 0.0
            if q_low in hay_title:
                score += 12.0
            if q_low in hay_path:
                score += 5.0
            if q_low in hay_body:
                score += 4.0 + min(6.0, hay_body.count(q_low) * 0.8)
            for tok in tokens:
                if tok in hay_title:
                    score += 3.0
                if tok in hay_body:
                    score += 1.0
            if score <= 0:
                continue

            # Find best matching snippet line
            snippet = ""
            match_line = 0
            for ln, line in enumerate(body.splitlines(), start=1):
                if q_low in line.lower() or any(t in line.lower() for t in tokens):
                    snippet = line.strip()[:260]
                    match_line = ln
                    break
            tags = fm.get("tags") if isinstance(fm.get("tags"), list) else []
            scored.append((
                score,
                {
                    "path": rel,
                    "title": title,
                    "category": cat,
                    "tags": [str(t) for t in tags][:6],
                    "summary": snippet,
                    "matched_section": f"Line {match_line}" if match_line else "파일명",
                    "matched_chunk": snippet,
                    "score": round(score, 2),
                    "similarity": 0.0,
                    "rrf_score": 0.0,
                    "graph_boosted": False,
                    "line": match_line,
                },
            ))

        scored.sort(key=lambda x: -x[0])
        return {
            "mode": "text",
            "engine": "Fast Text Search",
            "query": query,
            "results": [item for _, item in scored[:top_k]],
            "bridge_paths": [],
        }

    def get_related_notes(self, rel_path: str, top_k: int = 8) -> dict[str, Any]:
        """Compute zero-cost related notes from cached EmbeddingGemma 2 vectors (with tag/link fallback)."""
        abs_path = str(config.resolve_vault_path(rel_path, must_exist=True))
        rel = self._safe_rel(abs_path)
        meta_map = self.vault.get_note_meta_map()
        cur_meta = meta_map.get(rel)
        if not cur_meta:
            return {"source": "none", "items": []}

        cache_key = (rel, int(top_k), self.vault.index_revision)
        cached_res = self._related_cache.get(cache_key)
        if cached_res is not None:
            return cached_res

        def _store_and_return(result: dict[str, Any]) -> dict[str, Any]:
            if len(self._related_cache) > 64:
                self._related_cache.clear()
            self._related_cache[cache_key] = result
            return result

        # Try cached note embeddings from queue.db when using real vault
        db_path = config.LOG_DIR / "queue.db"
        if config.USE_REAL_RAG and db_path.is_file():
            try:
                import numpy as np

                st = db_path.stat()
                q_key = (str(db_path), int(st.st_mtime_ns), int(st.st_size))
                if self._queue_vec_cache is not None and self._queue_vec_cache[:3] == q_key:
                    vec_paths, vec_matrix = self._queue_vec_cache[3], self._queue_vec_cache[4]
                else:
                    with sqlite3.connect(str(db_path), timeout=3.0) as conn:
                        rows = conn.execute("SELECT filepath, embedding FROM note_embeddings WHERE embedding IS NOT NULL").fetchall()
                    p_list: list[str] = []
                    v_list: list[np.ndarray] = []
                    dim = 0
                    for fp, emb_raw in rows:
                        r_rel = self._safe_rel(fp)
                        if r_rel and emb_raw:
                            vec = np.asarray(json.loads(emb_raw), dtype=np.float32)
                            norm = float(np.linalg.norm(vec))
                            if norm > 0 and (dim == 0 or vec.shape[0] == dim):
                                dim = vec.shape[0]
                                p_list.append(r_rel)
                                v_list.append(vec / norm)
                    vec_paths = p_list
                    vec_matrix = np.vstack(v_list) if v_list else None
                    self._queue_vec_cache = (q_key[0], q_key[1], q_key[2], vec_paths, vec_matrix)

                if vec_matrix is not None and rel in vec_paths:
                    t_idx = vec_paths.index(rel)
                    scores = vec_matrix @ vec_matrix[t_idx]
                    sims: list[tuple[float, str]] = []
                    for i, other_rel in enumerate(vec_paths):
                        if i == t_idx or other_rel not in meta_map or meta_map[other_rel]["is_meta"]:
                            continue
                        sims.append((float(scores[i]), other_rel))
                    sims.sort(key=lambda x: -x[0])
                    outbound_set = {
                        lk["resolved_path"]
                        for lk in self.vault.get_outbound_map().get(rel, [])
                        if lk.get("resolved_path")
                    }
                    items = []
                    for sim, other_rel in sims[:top_k]:
                        om = meta_map[other_rel]
                        items.append({
                            "path": other_rel,
                            "title": om["title"],
                            "stem": om["stem"],
                            "category": om["category"],
                            "color": om["color"],
                            "similarity": round(sim, 4),
                            "already_linked": other_rel in outbound_set,
                            "summary": om["summary"][:140],
                        })
                    return _store_and_return({"source": "embeddinggemma-2", "items": items})
            except Exception:
                pass

        # Built-in vector cache (Ollama / OpenAI-compatible embeddings)
        vec_sims = self.search_index.get_related_by_vectors(rel, top_k=top_k + 4)
        if vec_sims is not None:
            outbound_set = {
                lk["resolved_path"]
                for lk in self.vault.get_outbound_map().get(rel, [])
                if lk.get("resolved_path")
            }
            items = []
            for sim, other_rel in vec_sims:
                om = meta_map.get(other_rel)
                if not om or om["is_meta"]:
                    continue
                items.append({
                    "path": other_rel,
                    "title": om["title"],
                    "stem": om["stem"],
                    "category": om["category"],
                    "color": om["color"],
                    "similarity": round(sim, 4),
                    "already_linked": other_rel in outbound_set,
                    "summary": om["summary"][:140],
                })
                if len(items) >= top_k:
                    break
            return _store_and_return({"source": self.search_index.get_config().get("provider", "embedding"), "items": items})

        # Built-in Zero-Model Section LSA semantic similarity
        lsa_sims = self.search_index.get_related_by_lsa(rel, top_k=top_k + 4)
        if lsa_sims:
            outbound_set = {
                lk["resolved_path"]
                for lk in self.vault.get_outbound_map().get(rel, [])
                if lk.get("resolved_path")
            }
            items = []
            for sim, other_rel in lsa_sims:
                om = meta_map.get(other_rel)
                if not om or om["is_meta"]:
                    continue
                items.append({
                    "path": other_rel,
                    "title": om["title"],
                    "stem": om["stem"],
                    "category": om["category"],
                    "color": om["color"],
                    "similarity": round(sim, 4),
                    "already_linked": other_rel in outbound_set,
                    "summary": om["summary"][:140],
                })
                if len(items) >= top_k:
                    break
            if items:
                return _store_and_return({"source": "local-lsa", "items": items})

        # Fallback: tag & shared-neighbor Jaccard similarity
        cur_tags = {t.lower() for t in cur_meta.get("tags", [])}
        outbound_set = {
            lk["resolved_path"]
            for lk in self.vault.get_outbound_map().get(rel, [])
            if lk.get("resolved_path")
        }
        inbound_set = {bk["source_path"] for bk in self.vault.get_inbound_map().get(rel, [])}
        cur_neighbors = outbound_set | inbound_set

        fallback_scores: list[tuple[float, str]] = []
        for other_rel, om in meta_map.items():
            if other_rel == rel or om["is_meta"]:
                continue
            ot = {t.lower() for t in om.get("tags", [])}
            tag_union = cur_tags | ot
            tag_sim = (len(cur_tags & ot) / len(tag_union)) if tag_union else 0.0
            o_out = {lk["resolved_path"] for lk in self.vault.get_outbound_map().get(other_rel, []) if lk.get("resolved_path")}
            o_in = {bk["source_path"] for bk in self.vault.get_inbound_map().get(other_rel, [])}
            o_nb = o_out | o_in
            nb_union = cur_neighbors | o_nb
            nb_sim = (len(cur_neighbors & o_nb) / len(nb_union)) if nb_union else 0.0
            cat_bonus = 0.08 if om["category"] == cur_meta["category"] else 0.0
            total = tag_sim * 0.6 + nb_sim * 0.35 + cat_bonus
            if total > 0.05:
                fallback_scores.append((total, other_rel))
        fallback_scores.sort(key=lambda x: -x[0])
        return _store_and_return({
            "source": "tag-graph-jaccard",
            "items": [
                {
                    "path": orel,
                    "title": meta_map[orel]["title"],
                    "stem": meta_map[orel]["stem"],
                    "category": meta_map[orel]["category"],
                    "color": meta_map[orel]["color"],
                    "similarity": round(min(1.0, sc), 3),
                    "already_linked": orel in outbound_set,
                    "summary": meta_map[orel]["summary"][:140],
                }
                for sc, orel in fallback_scores[:top_k]
            ],
        })

    def suggest_wikilinks(self, rel_path: str, text_snippet: str = "", top_k: int = 6) -> dict[str, Any]:
        """Suggest unlinked existing notes whose titles/keywords appear in the text or via related embeddings."""
        meta_map = self.vault.get_note_meta_map()
        norm_rel = rel_path.replace("\\", "/").lstrip("/")
        already_linked = {
            lk["resolved_path"]
            for lk in self.vault.get_outbound_map().get(norm_rel, [])
            if lk.get("resolved_path")
        }
        already_linked.add(norm_rel)

        low_text = (text_snippet or "").lower()
        suggestions: dict[str, dict[str, Any]] = {}

        # 1. Exact stem/title keyword mention in active editor text
        for orel, om in meta_map.items():
            if orel in already_linked or om["is_meta"]:
                continue
            stem_clean = re.sub(r"^\[[^\]]+\]\s*", "", om["stem"]).strip()
            candidates = [om["stem"], stem_clean]
            if om["title"] != om["stem"]:
                candidates.append(om["title"])
            for cand in candidates:
                if len(cand) >= 2 and cand.lower() in low_text:
                    suggestions[orel] = {
                        "path": orel,
                        "stem": om["stem"],
                        "title": om["title"],
                        "category": om["category"],
                        "color": om["color"],
                        "reason": f"본문 키워드 일치: '{cand}'",
                        "score": 0.95,
                        "insert_text": f"[[{om['stem']}]]",
                    }
                    break

        # 2. Latent Hebbian co-accessed notes (frequently opened together without explicit wikilink)
        if len(suggestions) < top_k and norm_rel in meta_map:
            try:
                latent = self.search_index.hebbian.get_latent_co_accessed(norm_rel, min_co_access=2.0, top_k=3)
            except Exception:
                latent = []
            for item in latent:
                p = item["path"]
                if p in already_linked or p in suggestions or p not in meta_map or meta_map[p]["is_meta"]:
                    continue
                om = meta_map[p]
                suggestions[p] = {
                    "path": p,
                    "stem": om["stem"],
                    "title": om["title"],
                    "category": om["category"],
                    "color": om["color"],
                    "reason": f"자주 함께 열람 ({item['co_access_count']:.0f}회)",
                    "score": round(min(0.92, 0.65 + float(item["weight"]) * 0.25), 3),
                    "insert_text": f"[[{om['stem']}]]",
                }
                if len(suggestions) >= top_k:
                    break

        # 3. Fill remaining slots with embedding/tag related unlinked notes
        if len(suggestions) < top_k and norm_rel in meta_map:
            rel_data = self.get_related_notes(norm_rel, top_k=top_k + 6)
            for item in rel_data["items"]:
                if item["path"] in already_linked or item["path"] in suggestions:
                    continue
                om = meta_map[item["path"]]
                suggestions[item["path"]] = {
                    "path": item["path"],
                    "stem": om["stem"],
                    "title": om["title"],
                    "category": om["category"],
                    "color": om["color"],
                    "reason": f"유사 노트 추천 ({item['similarity']:.2f})",
                    "score": float(item["similarity"]),
                    "insert_text": f"[[{om['stem']}]]",
                }
                if len(suggestions) >= top_k:
                    break

        ordered = sorted(suggestions.values(), key=lambda x: -x["score"])[:top_k]
        return {"suggestions": ordered}

    def run_vault_lint(self) -> dict[str, Any]:
        """Inspect active markdown notes for broken wikilinks, orphans, and _SCHEMA.md violations."""
        self.vault.ensure_link_index(force=True)
        meta_map = self.vault.get_note_meta_map()
        outbound_map = self.vault.get_outbound_map()
        inbound_map = self.vault.get_inbound_map()
        asset_names: set[str] = set()
        asset_rels: set[str] = set()
        for fp in self.vault.iter_vault_files(include_past=True, markdown_only=False):
            if fp.suffix.lower() in (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"):
                asset_names.add(fp.name.lower())
                asset_rels.add(config.to_rel_posix(fp).lower())

        broken_links: list[dict[str, Any]] = []
        orphans: list[dict[str, Any]] = []
        schema_issues: list[dict[str, Any]] = []

        for rel, meta in sorted(meta_map.items()):
            if meta["is_meta"]:
                continue
            outs = outbound_map.get(rel, [])
            ins = inbound_map.get(rel, [])
            resolved_out = [lk for lk in outs if lk.get("resolved_path")]

            for lk in outs:
                if not lk.get("resolved_path"):
                    t_clean = lk["target"].replace("\\", "/").strip().lower()
                    t_base = t_clean.rsplit("/", 1)[-1]
                    if t_clean in asset_rels or t_base in asset_names:
                        continue
                    broken_links.append({
                        "source_path": rel,
                        "source_title": meta["title"],
                        "target": lk["target"],
                        "line": lk["line"],
                        "context": lk["context"],
                    })

            if len(resolved_out) == 0 and len(ins) == 0:
                orphans.append({
                    "path": rel,
                    "title": meta["title"],
                    "category": meta["category"],
                })

            missing: list[str] = []
            fm = meta.get("frontmatter") or {}
            if not fm.get("title"):
                missing.append("title")
            if not fm.get("category"):
                missing.append("category")
            if not fm.get("tags"):
                missing.append("tags")
            if not meta.get("has_abstract"):
                missing.append("ABSTRACT 콜아웃")
            if missing:
                schema_issues.append({
                    "path": rel,
                    "title": meta["title"],
                    "category": meta["category"],
                    "missing": missing,
                })

        return {
            "total_checked": sum(1 for m in meta_map.values() if not m["is_meta"]),
            "broken_links": broken_links,
            "orphans": orphans,
            "schema_issues": schema_issues,
            "summary": {
                "broken_count": len(broken_links),
                "orphan_count": len(orphans),
                "schema_count": len(schema_issues),
            },
        }
