"""Unified XZ-physics + Y-time-axis 3D graph & 1-2 hop local graph builder."""

from __future__ import annotations

import math
import subprocess
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config
from .vault_service import VaultService


def _get_git_file_history(vault_root: Path) -> dict[str, list[dict[str, str]]]:
    """Return chronological [{date, hash, msg}] per relative posix .md path."""
    history: dict[str, list[dict[str, str]]] = defaultdict(list)
    if not (vault_root / ".git").exists():
        return history
    try:
        res = subprocess.run(
            ["git", "-c", "core.quotepath=false", "log", "--name-only", "--format=COMMIT:%aI|%h|%s"],
            cwd=str(vault_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
        )
        cur: dict[str, str] | None = None
        for line in res.stdout.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith("COMMIT:"):
                parts = s[7:].split("|", 2)
                cur = {
                    "date": parts[0][:10],
                    "hash": parts[1] if len(parts) > 1 else "",
                    "msg": parts[2] if len(parts) > 2 else "",
                }
            elif cur and s.lower().endswith(".md"):
                history[s.replace("\\", "/")].append(cur)
    except Exception:
        pass

    for rel in list(history.keys()):
        chron = list(reversed(history[rel]))
        dedup: list[dict[str, str]] = []
        for item in chron:
            if not dedup or dedup[-1]["date"] != item["date"]:
                dedup.append(item)
            else:
                dedup[-1] = item
        history[rel] = dedup
    return history


def _date_to_ts(date_str: str) -> float:
    try:
        return datetime.strptime(date_str[:10], "%Y-%m-%d").timestamp()
    except Exception:
        return datetime.now().timestamp()


class GraphBridge:
    def __init__(self, vault: VaultService, search_index: Any | None = None) -> None:
        self.vault = vault
        self.search_index = search_index
        self._cache: dict[str, Any] | None = None

    def invalidate(self) -> None:
        self._cache = None

    def _get_edge_weights(self, *, force_sync: bool = False) -> dict[tuple[str, str], dict[str, Any]]:
        if self.search_index is None:
            return {}
        try:
            hebbian = self.search_index.hebbian
            wmap = hebbian.get_edge_weights_map(explicit_only=True)
            if force_sync or not wmap:
                with self.search_index._lock:
                    conn = self.search_index._connect()
                    try:
                        hebbian.sync_explicit_edges(conn)
                        conn.commit()
                        wmap = hebbian.get_edge_weights_map(conn, explicit_only=True)
                    finally:
                        conn.close()
            return wmap
        except Exception:
            return {}

    def build_3d_graph(self, rebuild: bool = False) -> dict[str, Any]:
        if self._cache is not None and not rebuild:
            return self._cache

        self.vault.ensure_link_index(force=rebuild)
        meta_map = self.vault.get_note_meta_map()
        outbound_map = self.vault.get_outbound_map()
        inbound_map = self.vault.get_inbound_map()
        git_hist = _get_git_file_history(config.VAULT_ROOT)

        docs_raw: list[dict[str, Any]] = []
        for rel, meta in sorted(meta_map.items()):
            fname = Path(rel).name
            if fname.startswith("_") and not (
                fname in ("_LOG.md", "_SCHEMA.md", "_전체_대시보드.md") or fname.endswith("_지도.md")
            ):
                continue
            fp = config.VAULT_ROOT / rel
            if not fp.is_file():
                continue
            body_preview = meta["summary"]

            fm = meta.get("frontmatter") or {}
            fm_date = ""
            for dk in ("date", "created", "valid_at"):
                dv = str(fm.get(dk) or "").strip()
                if len(dv) >= 10 and dv[4] == "-" and dv[7] == "-":
                    fm_date = dv[:10]
                    break
            mtime_date = datetime.fromtimestamp(meta["mtime"]).strftime("%Y-%m-%d")

            hist = list(git_hist.get(rel, []))
            if not hist:
                hist = [{"date": fm_date or mtime_date, "hash": "local", "msg": "현재 파일"}]
            elif fm_date and fm_date < hist[0]["date"]:
                hist = [{"date": fm_date, "hash": "init", "msg": "초기 작성"}] + hist

            status_raw = str(fm.get("status") or "").lower()
            status = "superseded" if status_raw in ("superseded", "대체됨", "deprecated") else "valid"
            is_meta = bool(meta.get("is_meta")) or fname.startswith("_") or fname.endswith("_지도.md")

            docs_raw.append({
                "doc_id": rel,
                "stem": meta["stem"],
                "title": meta["title"],
                "category": meta["category"],
                "color": meta["color"],
                "tags": meta["tags"][:8],
                "summary": meta["summary"],
                "status": status,
                "is_meta": is_meta,
                "versions": hist,
                "preview": body_preview,
            })

        if not docs_raw:
            return {
                "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "total_docs": 0,
                "total_versions": 0,
                "total_doc_links": 0,
                "unique_dates": [],
                "categories": config.CATEGORY_COLORS,
                "ticks": [],
                "cat_centers": [],
                "docs": [],
                "version_nodes": [],
                "thread_edges": [],
                "doc_links": [],
                "unresolved_nodes": [],
                "unresolved_links": [],
                "tag_nodes": [],
                "tag_links": [],
            }

        all_dates = [v["date"] for d in docs_raw for v in d["versions"]]
        min_ts = min(_date_to_ts(d) for d in all_dates)
        max_ts = max(_date_to_ts(d) for d in all_dates)
        span = max(1.0, max_ts - min_ts)
        y_half = 20.0

        def ts_to_y(ts: float) -> float:
            return round(((ts - min_ts) / span) * (y_half * 2) - y_half, 3)

        # Initial XZ ring seed positions (d3-force continues live from these coordinates)
        by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for d in docs_raw:
            by_cat[d["category"]].append(d)

        preferred = list(config.get_vault_categories())
        cat_order = [c for c in preferred if c in by_cat] + sorted(
            c for c in by_cat if c not in preferred
        )
        cat_count = max(1, len(cat_order))
        ring_r = 10.5
        cat_centers: list[dict[str, Any]] = []
        valid_doc_ids = {d["doc_id"] for d in docs_raw}

        # Build resolved doc-level wikilink edges + unresolved ghost links (with Hebbian synapse weights)
        weight_map = self._get_edge_weights(force_sync=rebuild)
        doc_links: list[dict[str, Any]] = []
        seen_links: set[tuple[str, str]] = set()
        unresolved_map: dict[str, str] = {}
        unresolved_links: list[dict[str, str]] = []
        seen_unresolved: set[tuple[str, str]] = set()
        degree_counter: dict[str, int] = defaultdict(int)

        for d in docs_raw:
            src_id = d["doc_id"]
            for lk in outbound_map.get(src_id, []):
                dst_id = lk.get("resolved_path")
                if dst_id and dst_id in valid_doc_ids and dst_id != src_id:
                    key = (src_id, dst_id) if src_id <= dst_id else (dst_id, src_id)
                    if key not in seen_links:
                        seen_links.add(key)
                        winfo = weight_map.get(key)
                        doc_links.append({
                            "source_doc": src_id,
                            "target_doc": dst_id,
                            "weight": round(float(winfo["weight"]), 4) if winfo else 0.35,
                            "semantic_score": round(float(winfo["semantic_score"]), 4) if winfo else 0.0,
                            "structural_density": round(float(winfo["structural_density"]), 4) if winfo else 0.0,
                            "co_access_count": round(float(winfo["co_access_count"]), 2) if winfo else 0.0,
                        })
                        degree_counter[src_id] += 1
                        degree_counter[dst_id] += 1
                elif not dst_id and lk.get("target"):
                    t_key = f"unresolved::{lk['target'].lower()}"
                    unresolved_map.setdefault(t_key, lk["target"])
                    uk = (src_id, t_key)
                    if uk not in seen_unresolved:
                        seen_unresolved.add(uk)
                        unresolved_links.append({"source_doc": src_id, "target_unresolved": t_key})

        # Build tag nodes & edges
        tag_docs: dict[str, list[str]] = defaultdict(list)
        tag_display: dict[str, str] = {}
        for d in docs_raw:
            for tag in d["tags"]:
                tk = f"tag::{tag.lower()}"
                tag_display.setdefault(tk, tag)
                tag_docs[tk].append(d["doc_id"])

        # Include shared tags (used in >=2 docs) so the graph stays informative & fast
        tag_nodes = [
            {"id": tk, "label": f"#{tag_display[tk]}", "tag": tag_display[tk], "count": len(dids)}
            for tk, dids in sorted(tag_docs.items(), key=lambda x: -len(x[1]))
            if len(dids) >= 2
        ][:60]
        kept_tag_ids = {t["id"] for t in tag_nodes}
        tag_links = [
            {"source_doc": did, "target_tag": tk}
            for tk, dids in tag_docs.items()
            if tk in kept_tag_ids
            for did in dids
        ]

        unresolved_nodes = [
            {"id": uid, "label": label}
            for uid, label in sorted(unresolved_map.items())
        ]

        docs_out: list[dict[str, Any]] = []
        version_nodes: list[dict[str, Any]] = []
        thread_edges: list[dict[str, str]] = []

        for ci, cat in enumerate(cat_order):
            angle = (2 * math.pi * ci / cat_count) - math.pi / 4
            cx = round(math.cos(angle) * ring_r if cat_count > 1 else 0.0, 3)
            cz = round(math.sin(angle) * ring_r if cat_count > 1 else 0.0, 3)
            cat_docs = sorted(by_cat[cat], key=lambda x: (x["versions"][-1]["date"], x["title"]))
            cat_centers.append({
                "category": cat,
                "x": cx,
                "z": cz,
                "color": config.CATEGORY_COLORS.get(cat, "#737373"),
                "count": len(cat_docs),
            })

            for di, doc in enumerate(cat_docs):
                r = 0.8 * math.sqrt(di + 0.5) if len(cat_docs) > 1 else 0.0
                theta = di * 2.399963229728653
                ix = round(cx + math.cos(theta) * r, 3)
                iz = round(cz + math.sin(theta) * r, 3)
                deg = degree_counter.get(doc["doc_id"], 0)
                vers = doc["versions"]

                docs_out.append({
                    "doc_id": doc["doc_id"],
                    "stem": doc["stem"],
                    "title": doc["title"],
                    "category": doc["category"],
                    "color": doc["color"],
                    "tags": doc["tags"],
                    "summary": doc["summary"],
                    "degree": deg,
                    "is_orphan": deg == 0,
                    "is_meta": bool(doc.get("is_meta")),
                    "status": doc["status"],
                    "initial_x": ix,
                    "initial_z": iz,
                    "cat_cx": cx,
                    "cat_cz": cz,
                    "latest_date": vers[-1]["date"],
                    "latest_y": ts_to_y(_date_to_ts(vers[-1]["date"])),
                    "version_count": len(vers),
                    "preview": doc["preview"],
                })

                prev_nid: str | None = None
                for vi, ver in enumerate(vers):
                    is_latest = vi == len(vers) - 1
                    nid = f"{doc['doc_id']}@{vi}"
                    version_nodes.append({
                        "id": nid,
                        "doc_id": doc["doc_id"],
                        "date": ver["date"],
                        "y": ts_to_y(_date_to_ts(ver["date"])),
                        "commit_hash": ver["hash"],
                        "commit_msg": ver["msg"],
                        "version_idx": vi + 1,
                        "version_total": len(vers),
                        "is_latest": is_latest,
                        "status": doc["status"] if is_latest else "history",
                    })
                    if prev_nid is not None:
                        thread_edges.append({
                            "source": prev_nid,
                            "target": nid,
                            "doc_id": doc["doc_id"],
                        })
                    prev_nid = nid

        months = sorted({d[:7] for d in all_dates})
        ticks = []
        for m in months:
            clamped_ts = max(min_ts, min(max_ts, _date_to_ts(f"{m}-01")))
            ticks.append({"month": m, "y": ts_to_y(clamped_ts)})

        payload = {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "total_docs": len(docs_out),
            "total_versions": len(version_nodes),
            "total_doc_links": len(doc_links),
            "total_tags": len(tag_nodes),
            "total_unresolved": len(unresolved_nodes),
            "unique_dates": sorted(set(all_dates)),
            "categories": config.CATEGORY_COLORS,
            "ticks": ticks,
            "cat_centers": cat_centers,
            "docs": docs_out,
            "version_nodes": version_nodes,
            "thread_edges": thread_edges,
            "doc_links": doc_links,
            "unresolved_nodes": unresolved_nodes,
            "unresolved_links": unresolved_links,
            "tag_nodes": tag_nodes,
            "tag_links": tag_links,
        }
        self._cache = payload
        return payload

    def get_local_graph(self, rel_path: str, depth: int = 2) -> dict[str, Any]:
        """Return 1-2 hop neighborhood around a note for the Right Inspector mini graph."""
        self.vault.ensure_link_index()
        meta_map = self.vault.get_note_meta_map()
        outbound_map = self.vault.get_outbound_map()
        inbound_map = self.vault.get_inbound_map()

        norm = rel_path.replace("\\", "/").lstrip("/")
        if norm not in meta_map:
            return {"center": norm, "nodes": [], "edges": []}

        max_d = 1 if int(depth or 2) <= 1 else 2
        weight_map = self._get_edge_weights(force_sync=False)
        levels: dict[str, int] = {norm: 0}
        frontier = [norm]
        edges: list[dict[str, Any]] = []
        seen_edges: set[tuple[str, str]] = set()

        def _neighbors(node_id: str) -> list[tuple[str, str]]:
            res: list[tuple[str, str]] = []
            for lk in outbound_map.get(node_id, []):
                dst = lk.get("resolved_path")
                if dst and dst in meta_map and dst != node_id:
                    res.append((dst, "out"))
            for bk in inbound_map.get(node_id, []):
                src = bk["source_path"]
                if src in meta_map and src != node_id:
                    res.append((src, "in"))
            return res

        for hop in range(1, max_d + 1):
            next_frontier: list[str] = []
            for cur in frontier:
                for nb, direction in _neighbors(cur):
                    if nb not in levels:
                        if hop == 2 and len(levels) >= 24:
                            continue
                        levels[nb] = hop
                        next_frontier.append(nb)
                    if nb in levels:
                        key = (cur, nb) if direction == "out" else (nb, cur)
                        if key not in seen_edges:
                            seen_edges.add(key)
                            canon = (key[0], key[1]) if key[0] <= key[1] else (key[1], key[0])
                            winfo = weight_map.get(canon)
                            edges.append({
                                "source": key[0],
                                "target": key[1],
                                "hop": hop,
                                "weight": round(float(winfo["weight"]), 4) if winfo else 0.35,
                            })
            frontier = next_frontier

        nodes = [
            {
                "id": nid,
                "title": meta_map[nid]["title"],
                "stem": meta_map[nid]["stem"],
                "category": meta_map[nid]["category"],
                "color": meta_map[nid]["color"],
                "hop": lvl,
            }
            for nid, lvl in levels.items()
        ]
        return {"center": norm, "nodes": nodes, "edges": edges}
