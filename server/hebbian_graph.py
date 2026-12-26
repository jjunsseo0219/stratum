"""Hebbian Weighted Knowledge Graph service stored inside Stratum's derived vault_index.sqlite.

Computes dynamic synapse weights W in [0.15, 1.0] for wiki note pairs from 4 deterministic signals:
1. Semantic similarity (Section LSA mean vector cosine, or optional external neural embeddings, or tag Jaccard)
2. Structural density (in-note mention frequency, positional importance, and bidirectional link bonus)
3. Co-activation / Hebbian reinforcement (5-minute sliding window of note reads & AI co-citations)
4. Temporal half-life decay (30-day half-life on co-activation count)

Original Markdown notes remain 100% untouched for full Obsidian compatibility.
"""

from __future__ import annotations

import math
import re
import sqlite3
import threading
import time
from collections import defaultdict
from typing import Any

from . import config
from .vault_service import VaultService

MIN_WEIGHT = 0.15
MAX_WEIGHT = 1.0
CO_ACCESS_WINDOW_SEC = 300.0
CO_ACCESS_COOLDOWN_SEC = 10.0
HALF_LIFE_DAYS = 30.0
_HEBB_DECAY_RATE = 0.35

_REF_HEADING_RE = re.compile(
    r"^\s*#{1,3}\s*(?:연결\s*노트|관련\s*문서|참고\s*문헌|참고|references?|related\s*notes?|links?|see\s+also)\b",
    re.IGNORECASE,
)


def canonical_edge_key(a: str, b: str) -> tuple[str, str]:
    """Return canonical undirected edge key (min, max)."""
    return (a, b) if a <= b else (b, a)


def _clamp01(x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    return x


def decayed_co_access(count: float, last_activated: float, now_ts: float) -> float:
    if count <= 0.0:
        return 0.0
    if last_activated <= 0.0 or now_ts <= last_activated:
        return float(count)
    elapsed_days = (now_ts - last_activated) / 86400.0
    return float(count) * (0.5 ** (elapsed_days / HALF_LIFE_DAYS))


def compute_synapse_weight(
    semantic_score: float,
    structural_density: float,
    co_access_count: float,
    last_activated: float,
    now_ts: float,
) -> float:
    """Fuse semantic similarity, structural density, and time-decayed Hebbian co-access into [0.15, 1.0]."""
    eff_co = decayed_co_access(co_access_count, last_activated, now_ts)
    hebb_norm = 1.0 - math.exp(-_HEBB_DECAY_RATE * eff_co) if eff_co > 0.0 else 0.0
    raw = 0.35 * _clamp01(semantic_score) + 0.25 * _clamp01(structural_density) + 0.40 * hebb_norm
    w = MIN_WEIGHT + (MAX_WEIGHT - MIN_WEIGHT) * raw
    return round(max(MIN_WEIGHT, min(MAX_WEIGHT, w)), 4)


def _find_body_stats(body: str) -> tuple[int, int]:
    """Return (total_lines, reference_section_start_line_or_0)."""
    lines = (body or "").splitlines()
    total = max(1, len(lines))
    ref_line = 0
    in_fence = False
    fence_char = ""
    for ln, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            ch = stripped[:3]
            if not in_fence:
                in_fence = True
                fence_char = ch
            elif ch == fence_char:
                in_fence = False
            continue
        if not in_fence and _REF_HEADING_RE.match(line):
            ref_line = ln
            break
    return total, ref_line


class HebbianGraphService:
    """Manages the edge_weights derived table inside vault_index.sqlite."""

    def __init__(self, vault: VaultService, search_index: Any) -> None:
        self.vault = vault
        self.search_index = search_index
        self._lock = threading.RLock()
        self._db_path_seen = ""
        self._recent_accesses: list[tuple[float, str]] = []
        self._pair_cooldown: dict[tuple[str, str], float] = {}
        self._weights_cache: tuple[str, bool, float, dict[tuple[str, str], dict[str, Any]]] | None = None

    def _reset_if_db_changed(self, db_path_str: str) -> None:
        if db_path_str != self._db_path_seen:
            self._db_path_seen = db_path_str
            self._recent_accesses.clear()
            self._pair_cooldown.clear()
            self._weights_cache = None

    def clear_cache(self) -> None:
        with self._lock:
            self._weights_cache = None

    def _compute_structural_densities(
        self,
        conn: sqlite3.Connection,
    ) -> dict[tuple[str, str], float]:
        self.vault.ensure_link_index()
        meta_map = self.vault.get_note_meta_map()
        outbound_map = self.vault.get_outbound_map()

        body_stats: dict[str, tuple[int, int]] = {}
        try:
            for row in conn.execute("SELECT rel_path, body FROM notes WHERE is_past = 0").fetchall():
                body_stats[str(row["rel_path"])] = _find_body_stats(str(row["body"] or ""))
        except sqlite3.Error:
            pass

        directed: dict[tuple[str, str], list[float]] = defaultdict(list)
        for src_rel, links in outbound_map.items():
            if src_rel not in meta_map or meta_map[src_rel].get("is_meta"):
                continue
            total_lines, ref_line = body_stats.get(src_rel, (0, 0))
            for lk in links:
                dst_rel = lk.get("resolved_path")
                if not dst_rel or dst_rel == src_rel:
                    continue
                if dst_rel not in meta_map or meta_map[dst_rel].get("is_meta"):
                    continue
                ln = int(lk.get("line") or 1)
                if ref_line > 0 and ln >= ref_line:
                    pos_w = 0.40
                elif total_lines > 0:
                    ratio = ln / float(total_lines)
                    if ratio <= 0.25:
                        pos_w = 1.0
                    elif ratio <= 0.80:
                        pos_w = 0.75
                    else:
                        pos_w = 0.40
                else:
                    pos_w = 0.75
                directed[(src_rel, dst_rel)].append(pos_w)

        pairs: set[tuple[str, str]] = {canonical_edge_key(u, v) for (u, v) in directed}
        out: dict[tuple[str, str], float] = {}
        for u, v in pairs:
            list_uv = directed.get((u, v), [])
            list_vu = directed.get((v, u), [])

            def _dir_score(ws: list[float]) -> float:
                if not ws:
                    return 0.0
                avg_pos = sum(ws) / len(ws)
                freq_factor = 0.55 + 0.35 * min(1.0, math.log1p(len(ws) - 1) / math.log(4.0))
                return min(1.0, avg_pos * freq_factor)

            both = bool(list_uv and list_vu)
            density = max(_dir_score(list_uv), _dir_score(list_vu)) + (0.30 if both else 0.0)
            out[(u, v)] = round(_clamp01(density), 4)
        return out

    def _compute_semantic_pair_scores(
        self,
        conn: sqlite3.Connection,
        pairs: list[tuple[str, str]],
    ) -> dict[tuple[str, str], float]:
        if not pairs:
            return {}
        db_str = str(config.SEARCH_INDEX_FILE)
        out: dict[tuple[str, str], float] = {}

        # 1) Try optional configured external neural vectors first
        vec_lookup: dict[str, Any] = {}
        use_np_dot = False
        try:
            cfg = self.search_index.get_config()
            if cfg.get("provider") in ("ollama", "openai-compatible"):
                paths, mat = self.search_index._load_cached_vectors(
                    conn, str(cfg["provider"]), str(cfg["model"])
                )
                if paths and mat is not None:
                    import numpy as np

                    if isinstance(mat, np.ndarray):
                        vec_lookup = {p: mat[i] for i, p in enumerate(paths)}
                        use_np_dot = True
        except Exception:
            vec_lookup = {}

        # 2) Built-in Zero-Model Section LSA doc-level mean vectors
        if not vec_lookup:
            try:
                loaded = self.search_index._lsa._ensure_loaded(conn, db_str)
                if loaded is not None:
                    doc_paths = loaded[9]
                    doc_mat = loaded[10]
                    if doc_paths and doc_mat is not None:
                        vec_lookup = {p: doc_mat[i] for i, p in enumerate(doc_paths)}
                        use_np_dot = True
            except Exception:
                vec_lookup = {}

        meta_map = self.vault.get_note_meta_map()
        tag_sets: dict[str, set[str]] = {}
        for u, v in pairs:
            vu = vec_lookup.get(u) if use_np_dot else None
            vv = vec_lookup.get(v) if use_np_dot else None
            if vu is not None and vv is not None:
                sim = float(vu @ vv)
                out[(u, v)] = round(_clamp01(sim), 4)
                continue
            # Tag Jaccard fallback when LSA/neural vectors are unavailable
            if u not in tag_sets:
                tag_sets[u] = {str(t).lower() for t in meta_map.get(u, {}).get("tags", [])}
            if v not in tag_sets:
                tag_sets[v] = {str(t).lower() for t in meta_map.get(v, {}).get("tags", [])}
            tu, tv = tag_sets[u], tag_sets[v]
            union = tu | tv
            out[(u, v)] = round((len(tu & tv) / len(union)) if union else 0.0, 4)
        return out

    def sync_explicit_edges(self, conn: sqlite3.Connection, *, now_ts: float | None = None) -> int:
        """Recompute semantic + structural signals for all explicit wikilinks while preserving Hebbian history."""
        ts = time.time() if now_ts is None else float(now_ts)
        db_str = str(config.SEARCH_INDEX_FILE)
        with self._lock:
            self._reset_if_db_changed(db_str)
            struct_map = self._compute_structural_densities(conn)
            pairs = list(struct_map.keys())
            sem_map = self._compute_semantic_pair_scores(conn, pairs)

            existing: dict[tuple[str, str], tuple[float, float]] = {}
            for row in conn.execute(
                "SELECT src, dst, co_access_count, last_activated FROM edge_weights"
            ).fetchall():
                existing[(str(row["src"]), str(row["dst"]))] = (
                    float(row["co_access_count"] or 0.0),
                    float(row["last_activated"] or 0.0),
                )

            upserts: list[tuple[Any, ...]] = []
            for u, v in pairs:
                sem = sem_map.get((u, v), 0.0)
                st_d = struct_map.get((u, v), 0.0)
                co_cnt, last_act = existing.get((u, v), (0.0, 0.0))
                w = compute_synapse_weight(sem, st_d, co_cnt, last_act, ts)
                upserts.append((u, v, sem, st_d, co_cnt, last_act, w, 1, ts))

            # Demote removed explicit links: delete if no co-access history, else keep as latent
            stale_explicit = [
                row_key
                for row in conn.execute(
                    "SELECT src, dst, co_access_count FROM edge_weights WHERE is_explicit = 1"
                ).fetchall()
                if (row_key := (str(row["src"]), str(row["dst"]))) not in struct_map
            ]
            for u, v in stale_explicit:
                co_cnt, last_act = existing.get((u, v), (0.0, 0.0))
                if decayed_co_access(co_cnt, last_act, ts) >= 0.5:
                    sem_s = self._compute_semantic_pair_scores(conn, [(u, v)]).get((u, v), 0.0)
                    w = compute_synapse_weight(sem_s, 0.0, co_cnt, last_act, ts)
                    conn.execute(
                        "UPDATE edge_weights SET is_explicit = 0, structural_density = 0.0, semantic_score = ?, weight = ?, updated_at = ? WHERE src = ? AND dst = ?",
                        (sem_s, w, ts, u, v),
                    )
                else:
                    conn.execute("DELETE FROM edge_weights WHERE src = ? AND dst = ?", (u, v))

            if upserts:
                conn.executemany(
                    """
                    INSERT INTO edge_weights(src, dst, semantic_score, structural_density, co_access_count, last_activated, weight, is_explicit, updated_at)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(src, dst) DO UPDATE SET
                        semantic_score=excluded.semantic_score,
                        structural_density=excluded.structural_density,
                        weight=excluded.weight,
                        is_explicit=1,
                        updated_at=excluded.updated_at
                    """,
                    upserts,
                )
            self._weights_cache = None
            return len(upserts)

    def _boost_pair_locked(
        self,
        conn: sqlite3.Connection,
        rel_a: str,
        rel_b: str,
        delta: float,
        ts: float,
        *,
        respect_cooldown: bool = True,
    ) -> dict[str, Any] | None:
        if not rel_a or not rel_b or rel_a == rel_b:
            return None
        u, v = canonical_edge_key(rel_a, rel_b)
        if respect_cooldown:
            last_boost = self._pair_cooldown.get((u, v), 0.0)
            if last_boost > 0.0 and (ts - last_boost) < CO_ACCESS_COOLDOWN_SEC:
                return None

        row = conn.execute(
            "SELECT semantic_score, structural_density, co_access_count, last_activated, is_explicit FROM edge_weights WHERE src = ? AND dst = ?",
            (u, v),
        ).fetchone()
        if row is not None:
            sem = float(row["semantic_score"] or 0.0)
            st_d = float(row["structural_density"] or 0.0)
            prev_co = float(row["co_access_count"] or 0.0)
            prev_act = float(row["last_activated"] or 0.0)
            is_exp = int(row["is_explicit"] or 0)
            eff_co = decayed_co_access(prev_co, prev_act, ts)
        else:
            sem = self._compute_semantic_pair_scores(conn, [(u, v)]).get((u, v), 0.0)
            st_d = 0.0
            eff_co = 0.0
            is_exp = 0

        new_co = round(eff_co + delta, 4)
        new_w = compute_synapse_weight(sem, st_d, new_co, ts, ts)
        conn.execute(
            """
            INSERT INTO edge_weights(src, dst, semantic_score, structural_density, co_access_count, last_activated, weight, is_explicit, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(src, dst) DO UPDATE SET
                semantic_score=excluded.semantic_score,
                co_access_count=excluded.co_access_count,
                last_activated=excluded.last_activated,
                weight=excluded.weight,
                updated_at=excluded.updated_at
            """,
            (u, v, sem, st_d, new_co, ts, new_w, is_exp, ts),
        )
        self._pair_cooldown[(u, v)] = ts
        if len(self._pair_cooldown) > 512:
            cutoff = ts - CO_ACCESS_COOLDOWN_SEC * 2
            self._pair_cooldown = {k: val for k, val in self._pair_cooldown.items() if val >= cutoff}
        return {"src": u, "dst": v, "co_access_count": new_co, "weight": new_w, "is_explicit": bool(is_exp)}

    def record_note_access(self, rel_path: str, *, now_ts: float | None = None) -> list[dict[str, Any]]:
        """Record an intentional note open and Hebbian-boost all notes opened within the 5-minute window."""
        norm = (rel_path or "").replace("\\", "/").lstrip("/")
        if not norm or not norm.lower().endswith(".md") or norm.startswith("past/"):
            return []
        ts = time.time() if now_ts is None else float(now_ts)
        db_str = str(config.SEARCH_INDEX_FILE)
        boosted: list[dict[str, Any]] = []

        with self._lock:
            self._reset_if_db_changed(db_str)
            self._recent_accesses = [
                (t, p) for (t, p) in self._recent_accesses if (ts - t) <= CO_ACCESS_WINDOW_SEC
            ]
            # Collect unique recent peers (most recent first, cap at 8 to bound burst work)
            peers: list[str] = []
            for _, p in reversed(self._recent_accesses):
                if p != norm and p not in peers:
                    peers.append(p)
                    if len(peers) >= 8:
                        break

            self._recent_accesses.append((ts, norm))
            if len(self._recent_accesses) > 40:
                self._recent_accesses = self._recent_accesses[-40:]

            if not peers:
                return []

            with self.search_index._lock:
                conn = self.search_index._connect()
                try:
                    for peer in peers:
                        res = self._boost_pair_locked(conn, peer, norm, 1.0, ts, respect_cooldown=True)
                        if res is not None:
                            boosted.append(res)
                    if boosted:
                        conn.commit()
                        self._weights_cache = None
                finally:
                    conn.close()
        return boosted

    def record_co_citation(
        self,
        paths: list[str],
        *,
        boost: float = 0.5,
        now_ts: float | None = None,
    ) -> int:
        """Boost pairs of notes co-cited together in an AI RAG answer."""
        uniq: list[str] = []
        for p in paths or []:
            norm = (p or "").replace("\\", "/").lstrip("/")
            if norm and norm.lower().endswith(".md") and not norm.startswith("past/") and norm not in uniq:
                uniq.append(norm)
                if len(uniq) >= 6:
                    break
        if len(uniq) < 2:
            return 0
        ts = time.time() if now_ts is None else float(now_ts)
        db_str = str(config.SEARCH_INDEX_FILE)
        count = 0
        with self._lock:
            self._reset_if_db_changed(db_str)
            with self.search_index._lock:
                conn = self.search_index._connect()
                try:
                    for i in range(len(uniq)):
                        for j in range(i + 1, len(uniq)):
                            if self._boost_pair_locked(conn, uniq[i], uniq[j], boost, ts, respect_cooldown=True) is not None:
                                count += 1
                    if count > 0:
                        conn.commit()
                        self._weights_cache = None
                finally:
                    conn.close()
        return count

    def get_edge_weights_map(
        self,
        conn: sqlite3.Connection | None = None,
        *,
        explicit_only: bool = True,
        now_ts: float | None = None,
    ) -> dict[tuple[str, str], dict[str, Any]]:
        """Return live time-decayed edge_weights map keyed by canonical (src, dst)."""
        db_path = config.SEARCH_INDEX_FILE
        db_str = str(db_path)
        ts = time.time() if now_ts is None else float(now_ts)
        with self._lock:
            self._reset_if_db_changed(db_str)
            if (
                self._weights_cache is not None
                and self._weights_cache[0] == db_str
                and self._weights_cache[1] == explicit_only
                and abs(ts - self._weights_cache[2]) < 60.0
                and now_ts is None
            ):
                return self._weights_cache[3]

        own_conn = False
        if conn is None:
            if not db_path.is_file():
                return {}
            conn = self.search_index._connect()
            own_conn = True

        result: dict[tuple[str, str], dict[str, Any]] = {}
        try:
            sql = (
                "SELECT src, dst, semantic_score, structural_density, co_access_count, last_activated, is_explicit "
                "FROM edge_weights"
            )
            if explicit_only:
                sql += " WHERE is_explicit = 1"
            for row in conn.execute(sql).fetchall():
                u = str(row["src"])
                v = str(row["dst"])
                sem = float(row["semantic_score"] or 0.0)
                st_d = float(row["structural_density"] or 0.0)
                co_cnt = float(row["co_access_count"] or 0.0)
                last_act = float(row["last_activated"] or 0.0)
                eff_co = decayed_co_access(co_cnt, last_act, ts)
                w = compute_synapse_weight(sem, st_d, co_cnt, last_act, ts)
                result[(u, v)] = {
                    "weight": w,
                    "semantic_score": round(sem, 4),
                    "structural_density": round(st_d, 4),
                    "co_access_count": round(eff_co, 3),
                    "last_activated": last_act,
                    "is_explicit": bool(row["is_explicit"]),
                }
        except sqlite3.Error:
            return {}
        finally:
            if own_conn:
                conn.close()

        with self._lock:
            if now_ts is None:
                self._weights_cache = (db_str, explicit_only, ts, result)
        return result

    def get_latent_co_accessed(
        self,
        rel_path: str,
        *,
        min_co_access: float = 2.0,
        top_k: int = 4,
        now_ts: float | None = None,
    ) -> list[dict[str, Any]]:
        """Return unlinked notes frequently co-accessed with rel_path."""
        norm = (rel_path or "").replace("\\", "/").lstrip("/")
        if not norm or not config.SEARCH_INDEX_FILE.is_file():
            return []
        ts = time.time() if now_ts is None else float(now_ts)
        items: list[dict[str, Any]] = []
        with self.search_index._lock:
            conn = self.search_index._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT src, dst, semantic_score, co_access_count, last_activated
                    FROM edge_weights
                    WHERE is_explicit = 0 AND (src = ? OR dst = ?)
                    """,
                    (norm, norm),
                ).fetchall()
                for row in rows:
                    u = str(row["src"])
                    v = str(row["dst"])
                    other = v if u == norm else u
                    eff_co = decayed_co_access(
                        float(row["co_access_count"] or 0.0),
                        float(row["last_activated"] or 0.0),
                        ts,
                    )
                    if eff_co < min_co_access:
                        continue
                    sem = float(row["semantic_score"] or 0.0)
                    w = compute_synapse_weight(sem, 0.0, eff_co, ts, ts)
                    items.append(
                        {
                            "path": other,
                            "co_access_count": round(eff_co, 2),
                            "semantic_score": round(sem, 4),
                            "weight": w,
                        }
                    )
            except sqlite3.Error:
                return []
            finally:
                conn.close()
        items.sort(key=lambda x: (-x["weight"], -x["co_access_count"]))
        return items[:top_k]

    def apply_decay_sweep(
        self,
        *,
        now_ts: float | None = None,
        prune_threshold: float = 0.05,
    ) -> dict[str, int]:
        """Materialize half-life decay across edge_weights, prune expired latent edges, and re-sync explicit links."""
        ts = time.time() if now_ts is None else float(now_ts)
        updated = 0
        pruned = 0
        with self._lock:
            with self.search_index._lock:
                conn = self.search_index._connect()
                try:
                    rows = conn.execute(
                        "SELECT src, dst, semantic_score, structural_density, co_access_count, last_activated, is_explicit FROM edge_weights"
                    ).fetchall()
                    for row in rows:
                        u = str(row["src"])
                        v = str(row["dst"])
                        sem = float(row["semantic_score"] or 0.0)
                        st_d = float(row["structural_density"] or 0.0)
                        co_cnt = float(row["co_access_count"] or 0.0)
                        last_act = float(row["last_activated"] or 0.0)
                        is_exp = int(row["is_explicit"] or 0)
                        eff_co = decayed_co_access(co_cnt, last_act, ts)
                        if is_exp == 0 and eff_co < prune_threshold:
                            conn.execute("DELETE FROM edge_weights WHERE src = ? AND dst = ?", (u, v))
                            pruned += 1
                            continue
                        new_w = compute_synapse_weight(sem, st_d, eff_co, ts, ts)
                        new_act = ts if eff_co > 0.0 else 0.0
                        conn.execute(
                            "UPDATE edge_weights SET co_access_count = ?, last_activated = ?, weight = ?, updated_at = ? WHERE src = ? AND dst = ?",
                            (round(eff_co, 4), new_act, new_w, ts, u, v),
                        )
                        updated += 1
                    synced = self.sync_explicit_edges(conn, now_ts=ts)
                    conn.commit()
                    self._weights_cache = None
                    total = int(conn.execute("SELECT COUNT(*) FROM edge_weights").fetchone()[0])
                finally:
                    conn.close()
        return {"updated": updated, "pruned": pruned, "synced": synced, "total": total}

    def get_top_synapses(
        self,
        limit: int = 20,
        *,
        include_latent: bool = False,
        now_ts: float | None = None,
    ) -> list[dict[str, Any]]:
        """Return top strengthened synapse pairs enriched with note metadata."""
        safe_limit = max(1, min(int(limit or 20), 100))
        self.vault.ensure_link_index()
        meta_map = self.vault.get_note_meta_map()
        wmap = self.get_edge_weights_map(explicit_only=not include_latent, now_ts=now_ts)
        ordered = sorted(wmap.items(), key=lambda x: -float(x[1]["weight"]))
        out: list[dict[str, Any]] = []
        for (u, v), info in ordered:
            mu = meta_map.get(u)
            mv = meta_map.get(v)
            if not mu or not mv:
                continue
            out.append(
                {
                    "src": u,
                    "src_title": mu["title"],
                    "src_category": mu["category"],
                    "dst": v,
                    "dst_title": mv["title"],
                    "dst_category": mv["category"],
                    **info,
                }
            )
            if len(out) >= safe_limit:
                break
        return out
