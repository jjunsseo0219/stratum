"""Vault file operations, .obsidian config loader, wikilink index, rename rewriter, recovery, and git."""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

import yaml

from . import config

logger = logging.getLogger("stratum.vault")

FRONTMATTER_RE = re.compile(r"^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)")
WIKILINK_RE = re.compile(r"(!?)\[\[([^\r\n]+?)\]\](?!\])")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)
FENCE_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
INLINE_TAG_RE = re.compile(r"(?:^|\s)#([^\s#\[\],.;:!?()]+)")


def compute_unified_diff(
    old_content: str,
    new_content: str,
    from_label: str = "before",
    to_label: str = "after",
    max_lines: int = 2000,
) -> dict[str, Any]:
    """Compute structured unified diff lines and stats between two text snapshots."""
    old_lines = old_content.splitlines()
    new_lines = new_content.splitlines()
    diff_lines: list[dict[str, Any]] = []
    added = 0
    removed = 0
    old_ln = 0
    new_ln = 0

    for line in difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=from_label,
        tofile=to_label,
        lineterm="",
        n=3,
    ):
        if line.startswith("---") or line.startswith("+++"):
            continue
        if line.startswith("@@"):
            m = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
            if m:
                old_ln = int(m.group(1))
                new_ln = int(m.group(2))
            diff_lines.append({"type": "hunk", "text": line, "old_line": None, "new_line": None})
        elif line.startswith("+"):
            added += 1
            diff_lines.append({"type": "add", "text": line[1:], "old_line": None, "new_line": new_ln})
            new_ln += 1
        elif line.startswith("-"):
            removed += 1
            diff_lines.append({"type": "del", "text": line[1:], "old_line": old_ln, "new_line": None})
            old_ln += 1
        else:
            diff_lines.append(
                {
                    "type": "ctx",
                    "text": line[1:] if line.startswith(" ") else line,
                    "old_line": old_ln,
                    "new_line": new_ln,
                }
            )
            old_ln += 1
            new_ln += 1

    return {
        "diff_lines": diff_lines[:max_lines],
        "truncated": len(diff_lines) > max_lines,
        "stats": {"added": added, "removed": removed},
    }


def _json_safe(val: Any) -> Any:
    """Recursively convert YAML-native date/datetime/bytes/set values into JSON-safe primitives."""
    if isinstance(val, datetime):
        return val.isoformat(sep=" ", timespec="minutes")
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, dict):
        return {str(k): _json_safe(v) for k, v in val.items()}
    if isinstance(val, (list, tuple, set)):
        return [_json_safe(v) for v in val]
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return val


def parse_frontmatter(raw: str) -> tuple[dict[str, Any], str, bool]:
    """Parse YAML frontmatter safely, returning (metadata_dict, body, has_frontmatter)."""
    m = FRONTMATTER_RE.match(raw)
    if not m:
        return {}, raw, False
    fm_text = m.group(1)
    body = raw[m.end():]
    data: dict[str, Any] = {}
    try:
        loaded = yaml.safe_load(fm_text)
        if isinstance(loaded, dict):
            data = _json_safe(loaded)
    except Exception:
        # Line-based fallback so quirky YAML never crashes note reading
        for line in fm_text.splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            key = k.strip()
            val = v.strip().strip('"').strip("'")
            if key == "tags" and val.startswith("[") and val.endswith("]"):
                data[key] = [t.strip().strip('"').strip("'") for t in val[1:-1].split(",") if t.strip()]
            elif key:
                data[key] = val
    return data, body, True


def normalize_tags(fm: dict[str, Any], body: str) -> list[str]:
    """Collect unique tags from YAML frontmatter and inline #tags (excluding code fences)."""
    tags: list[str] = []
    seen: set[str] = set()

    def _add(t: str) -> None:
        cleaned = str(t).strip().lstrip("#").strip('"').strip("'")
        if not cleaned or cleaned.isdigit():
            return
        low = cleaned.lower()
        if low not in seen:
            seen.add(low)
            tags.append(cleaned)

    raw_tags = fm.get("tags")
    if isinstance(raw_tags, list):
        for item in raw_tags:
            _add(str(item))
    elif isinstance(raw_tags, str):
        for item in raw_tags.strip("[]").split(","):
            _add(item)

    clean_body = FENCE_RE.sub("", body)
    # Ignore headings lines that start with `# `
    for line in clean_body.splitlines():
        if re.match(r"^\s*#{1,6}\s", line):
            continue
        for tm in INLINE_TAG_RE.finditer(line):
            _add(tm.group(1))
    return tags


def parse_wikilink_token(inner: str) -> dict[str, str]:
    """Split a wikilink inner string into target, heading, alias."""
    alias = ""
    left = inner
    if "|" in inner:
        left, alias = inner.split("|", 1)
    heading = ""
    target = left.strip()
    if "#" in left:
        target, heading = left.split("#", 1)
        target = target.strip()
        heading = heading.strip()
    return {"target": target, "heading": heading, "alias": alias.strip(), "raw": inner.strip()}


def extract_wikilinks(body: str) -> list[dict[str, Any]]:
    """Extract wikilinks outside fenced code blocks with line numbers."""
    links: list[dict[str, Any]] = []
    in_fence = False
    fence_char = ""
    for line_no, line in enumerate(body.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            ch = stripped[:3]
            if not in_fence:
                in_fence = True
                fence_char = ch
            elif ch == fence_char:
                in_fence = False
            continue
        if in_fence:
            continue
        scan_line = re.sub(r"`[^`]*`", "", line)
        for m in WIKILINK_RE.finditer(scan_line):
            is_embed = m.group(1) == "!"
            parsed = parse_wikilink_token(m.group(2))
            if not parsed["target"]:
                continue
            links.append({**parsed, "embed": is_embed, "line": line_no, "context": line.strip()[:180]})
    return links


def extract_headings(body: str) -> list[dict[str, Any]]:
    """Extract markdown headings outside fenced code blocks."""
    headings: list[dict[str, Any]] = []
    in_fence = False
    fence_char = ""
    for line_no, line in enumerate(body.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            ch = stripped[:3]
            if not in_fence:
                in_fence = True
                fence_char = ch
            elif ch == fence_char:
                in_fence = False
            continue
        if in_fence:
            continue
        m = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if m:
            headings.append({"level": len(m.group(1)), "text": m.group(2).strip(), "line": line_no})
    return headings


def extract_summary(fm: dict[str, Any], body: str) -> str:
    if isinstance(fm.get("summary"), str) and fm["summary"].strip():
        return re.sub(r"\s+", " ", fm["summary"]).strip()[:200]
    in_abstract = False
    for line in body.splitlines():
        s = line.strip()
        if re.match(r"^>\s*\[!ABSTRACT\]", s, re.IGNORECASE):
            in_abstract = True
            continue
        if in_abstract:
            if s.startswith(">"):
                txt = re.sub(r"^>\s*", "", s).strip()
                if txt:
                    return re.sub(r"\s+", " ", txt)[:200]
                continue
            in_abstract = False
        if not s or s.startswith("#") or s.startswith("---") or s.startswith("> [!"):
            continue
        cleaned = re.sub(r"^>\s*", "", s)
        cleaned = re.sub(r"\[\[([^|\]]+)\|?[^\]]*\]\]", r"\1", cleaned)
        if cleaned:
            return re.sub(r"\s+", " ", cleaned)[:200]
    return ""


def _read_json_safe(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


class VaultService:
    """Manages vault indexing, file CRUD, .obsidian compatibility, recovery snapshots, and git."""

    def __init__(self) -> None:
        self._last_snapshot_ts: dict[str, float] = {}
        self._link_index_dirty = True
        self._index_revision = 0
        self._stem_to_path: dict[str, str] = {}
        self._title_to_path: dict[str, str] = {}
        self._rel_no_ext_to_path: dict[str, str] = {}
        self._outbound_by_path: dict[str, list[dict[str, Any]]] = {}
        self._inbound_by_path: dict[str, list[dict[str, Any]]] = {}
        self._note_meta_by_path: dict[str, dict[str, Any]] = {}

    @property
    def index_revision(self) -> int:
        return self._index_revision

    def invalidate_index(self) -> None:
        self._link_index_dirty = True
        self._index_revision += 1

    def update_note_in_index(self, rel: str, raw: str, mtime: float) -> bool:
        """Incrementally update a single markdown note in the in-memory link index.

        Returns True if graph-level metadata or resolved link targets changed
        (or if a full index rebuild was required).
        """
        if self._link_index_dirty or rel not in self._note_meta_by_path:
            self.invalidate_index()
            return True
        if rel.startswith("past/"):
            return False

        old_meta = self._note_meta_by_path[rel]
        fm, body, has_fm = parse_frontmatter(raw)
        stem = Path(rel).stem
        title = str(fm.get("title") or stem).strip()
        # Title change can affect wikilink resolution from other notes -> full rebuild
        if old_meta["title"].lower() != title.lower():
            self.invalidate_index()
            return True

        cat = str(fm.get("category") or "").strip() or config.infer_category(rel)
        tags = normalize_tags(fm, body)
        summary = extract_summary(fm, body)
        links = extract_wikilinks(body)

        # Remove old outbound edges from inbound index
        old_outbound = self._outbound_by_path.get(rel, [])
        old_targets: set[str] = set()
        for old_lk in old_outbound:
            dst = old_lk.get("resolved_path")
            if dst and dst != rel:
                old_targets.add(dst)
                in_list = self._inbound_by_path.get(dst)
                if in_list:
                    filtered = [item for item in in_list if item.get("source_path") != rel]
                    if filtered:
                        self._inbound_by_path[dst] = filtered
                    else:
                        self._inbound_by_path.pop(dst, None)

        # Resolve and insert new outbound edges
        resolved_list: list[dict[str, Any]] = []
        new_targets: set[str] = set()
        for lk in links:
            if lk["embed"]:
                ext = Path(lk["target"]).suffix.lower()
                if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".pdf"):
                    continue
            dst_rel = self.resolve_wikilink_target(lk["target"])
            entry = {**lk, "resolved_path": dst_rel}
            resolved_list.append(entry)
            if dst_rel and dst_rel != rel:
                new_targets.add(dst_rel)
                self._inbound_by_path.setdefault(dst_rel, []).append({
                    "source_path": rel,
                    "source_title": title,
                    "category": cat,
                    "line": lk["line"],
                    "context": lk["context"],
                    "alias": lk["alias"],
                    "heading": lk["heading"],
                })

        self._outbound_by_path[rel] = resolved_list
        self._note_meta_by_path[rel] = {
            "path": rel,
            "stem": stem,
            "title": title,
            "category": cat,
            "color": config.get_category_color(cat),
            "tags": tags,
            "summary": summary,
            "frontmatter": fm,
            "has_frontmatter": has_fm,
            "is_meta": Path(rel).name.startswith("_"),
            "has_abstract": bool(re.search(r">\s*\[!ABSTRACT\]", body, re.IGNORECASE)),
            "mtime": mtime,
        }
        self._index_revision += 1

        return bool(
            old_meta["category"] != cat
            or old_meta["tags"] != tags
            or old_meta["summary"] != summary
            or old_targets != new_targets
        )

    def load_obsidian_config(self) -> dict[str, Any]:
        obs_dir = config.VAULT_ROOT / ".obsidian"
        app_cfg = _read_json_safe(obs_dir / "app.json")
        appearance_cfg = _read_json_safe(obs_dir / "appearance.json")
        graph_cfg = _read_json_safe(obs_dir / "graph.json")

        enabled_snippets = appearance_cfg.get("enabledCssSnippets", [])
        if not isinstance(enabled_snippets, list):
            enabled_snippets = []
        hide_sub_folders = False
        if "hide-subnotes" in enabled_snippets:
            hide_sub_folders = True
        else:
            snippet_file = obs_dir / "snippets" / "hide-subnotes.css"
            if snippet_file.is_file():
                hide_sub_folders = True

        theme_raw = str(appearance_cfg.get("theme", "obsidian")).lower()
        theme = "light" if theme_raw == "moonstone" else "dark"

        return {
            "vault_root": str(config.VAULT_ROOT),
            "vault_name": config.VAULT_ROOT.name,
            "use_real_rag": config.USE_REAL_RAG,
            "theme": theme,
            "showInlineTitle": bool(app_cfg.get("showInlineTitle", True)),
            "readableLineLength": bool(app_cfg.get("readableLineLength", True)),
            "strictLineBreaks": bool(app_cfg.get("strictLineBreaks", False)),
            "foldHeading": bool(app_cfg.get("foldHeading", True)),
            "foldIndent": bool(app_cfg.get("foldIndent", True)),
            "alwaysUpdateLinks": bool(app_cfg.get("alwaysUpdateLinks", True)),
            "hideSubFolders": hide_sub_folders,
            "categories": list(config.get_vault_categories()),
            "categoryColors": config.CATEGORY_COLORS,
            "graph": {
                "showTags": bool(graph_cfg.get("showTags", True)),
                "showAttachments": bool(graph_cfg.get("showAttachments", False)),
                "hideUnresolved": bool(graph_cfg.get("hideUnresolved", True)),
                "showOrphans": bool(graph_cfg.get("showOrphans", True)),
                "centerStrength": float(graph_cfg.get("centerStrength", 0.5)),
                "repelStrength": float(graph_cfg.get("repelStrength", 10.0)),
                "linkStrength": float(graph_cfg.get("linkStrength", 1.0)),
                "linkDistance": float(graph_cfg.get("linkDistance", 250.0)),
            },
        }

    def _should_skip_dir(self, name: str, include_past: bool, hide_sub: bool) -> bool:
        if name in config.SKIP_DIRS or name.startswith(".") or config.is_sensitive_path(name):
            return True
        if not include_past and name == "past":
            return True
        if hide_sub and "_sub" in name.lower():
            return True
        return False

    def iter_vault_files(self, include_past: bool = False, markdown_only: bool = False) -> list[Path]:
        obs = self.load_obsidian_config()
        hide_sub = obs["hideSubFolders"]
        out: list[Path] = []
        if not config.VAULT_ROOT.exists():
            return out
        for root, dirs, files in os.walk(config.VAULT_ROOT):
            dirs[:] = sorted(d for d in dirs if not self._should_skip_dir(d, include_past, hide_sub))
            for fname in sorted(files):
                if fname.startswith("."):
                    continue
                ext = Path(fname).suffix.lower()
                if markdown_only and ext != ".md":
                    continue
                if ext not in config.SUPPORTED_EXTENSIONS:
                    continue
                candidate = Path(root) / fname
                try:
                    rel = config.to_rel_posix(candidate)
                except (ValueError, OSError):
                    continue
                if any(part.startswith(".") or part in config.SKIP_DIRS for part in rel.split("/")):
                    continue
                if config.is_sensitive_path(rel):
                    continue
                out.append(candidate)
        return out

    def list_vault_tree(self, include_past: bool = False) -> dict[str, Any]:
        obs = self.load_obsidian_config()
        hide_sub = obs["hideSubFolders"]
        category_counts: Counter[str] = Counter()
        files_flat: list[dict[str, Any]] = []
        total_md = 0

        def build_dir(dir_path: Path) -> list[dict[str, Any]]:
            nonlocal total_md
            entries: list[dict[str, Any]] = []
            try:
                children = sorted(dir_path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            except OSError:
                return entries
            for child in children:
                try:
                    is_dir = child.is_dir()
                except OSError:
                    continue
                if is_dir:
                    if self._should_skip_dir(child.name, include_past, hide_sub):
                        continue
                    try:
                        rel = config.to_rel_posix(child)
                    except (ValueError, OSError):
                        continue
                    if any(part.startswith(".") or part in config.SKIP_DIRS for part in rel.split("/")):
                        continue
                    if config.is_sensitive_path(rel):
                        continue
                    sub = build_dir(child)
                    entries.append({
                        "type": "folder",
                        "name": child.name,
                        "path": rel,
                        "children": sub,
                        "count": sum(c.get("count", 1) if c["type"] == "folder" else 1 for c in sub),
                    })
                else:
                    if child.name.startswith("."):
                        continue
                    ext = child.suffix.lower()
                    kind = config.SUPPORTED_EXTENSIONS.get(ext)
                    if not kind:
                        continue
                    try:
                        rel = config.to_rel_posix(child)
                        stat = child.stat()
                    except (ValueError, OSError):
                        continue
                    if any(part.startswith(".") or part in config.SKIP_DIRS for part in rel.split("/")):
                        continue
                    if config.is_sensitive_path(rel):
                        continue
                    cat = config.infer_category(rel)
                    if kind == "markdown":
                        total_md += 1
                        if not child.name.startswith("_") and not rel.startswith("past/"):
                            category_counts[cat] += 1
                    item = {
                        "type": "file",
                        "kind": kind,
                        "ext": ext,
                        "name": child.name,
                        "stem": child.stem,
                        "path": rel,
                        "category": cat,
                        "size": stat.st_size,
                        "mtime": stat.st_mtime,
                        "mtime_str": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
                        "is_meta": child.name.startswith("_"),
                    }
                    entries.append(item)
                    files_flat.append(item)
            return entries

        tree = build_dir(config.VAULT_ROOT)
        return {
            "vault_name": config.VAULT_ROOT.name,
            "vault_root": str(config.VAULT_ROOT),
            "total_markdown": total_md,
            "total_files": len(files_flat),
            "category_counts": dict(category_counts),
            "tree": tree,
            "files": files_flat,
        }

    def ensure_link_index(self, force: bool = False) -> None:
        if not self._link_index_dirty and not force:
            return
        stem_map: dict[str, str] = {}
        title_map: dict[str, str] = {}
        rel_no_ext_map: dict[str, str] = {}
        outbound: dict[str, list[dict[str, Any]]] = {}
        inbound: dict[str, list[dict[str, Any]]] = defaultdict(list)
        meta_map: dict[str, dict[str, Any]] = {}

        md_files = self.iter_vault_files(include_past=False, markdown_only=True)
        raw_links_by_doc: dict[str, list[dict[str, Any]]] = {}

        for fp in md_files:
            rel = config.to_rel_posix(fp)
            try:
                raw = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            fm, body, has_fm = parse_frontmatter(raw)
            title = str(fm.get("title") or fp.stem).strip()
            cat = str(fm.get("category") or "").strip() or config.infer_category(rel)
            tags = normalize_tags(fm, body)
            summary = extract_summary(fm, body)
            stem_key = fp.stem.lower()
            stem_map.setdefault(stem_key, rel)
            title_map.setdefault(title.lower(), rel)
            rel_no_ext_map[rel[:-3].lower() if rel.lower().endswith(".md") else rel.lower()] = rel

            meta_map[rel] = {
                "path": rel,
                "stem": fp.stem,
                "title": title,
                "category": cat,
                "color": config.get_category_color(cat),
                "tags": tags,
                "summary": summary,
                "frontmatter": fm,
                "has_frontmatter": has_fm,
                "is_meta": fp.name.startswith("_"),
                "has_abstract": bool(re.search(r">\s*\[!ABSTRACT\]", body, re.IGNORECASE)),
                "mtime": fp.stat().st_mtime,
            }
            raw_links_by_doc[rel] = extract_wikilinks(body)

        self._stem_to_path = stem_map
        self._title_to_path = title_map
        self._rel_no_ext_to_path = rel_no_ext_map

        for src_rel, links in raw_links_by_doc.items():
            resolved_list: list[dict[str, Any]] = []
            for lk in links:
                if lk["embed"]:
                    # Skip image/pdf embeds for note link graph
                    ext = Path(lk["target"]).suffix.lower()
                    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".pdf"):
                        continue
                dst_rel = self.resolve_wikilink_target(lk["target"])
                entry = {**lk, "resolved_path": dst_rel}
                resolved_list.append(entry)
                if dst_rel and dst_rel != src_rel:
                    src_meta = meta_map.get(src_rel, {})
                    inbound[dst_rel].append({
                        "source_path": src_rel,
                        "source_title": src_meta.get("title", Path(src_rel).stem),
                        "category": src_meta.get("category", "기타"),
                        "line": lk["line"],
                        "context": lk["context"],
                        "alias": lk["alias"],
                        "heading": lk["heading"],
                    })
            outbound[src_rel] = resolved_list

        self._outbound_by_path = outbound
        self._inbound_by_path = dict(inbound)
        self._note_meta_by_path = meta_map
        self._link_index_dirty = False
        self._index_revision += 1

    def resolve_wikilink_target(self, target: str) -> str | None:
        if not target:
            return None
        cleaned = target.replace("\\", "/").strip()
        if cleaned.lower().endswith(".md"):
            cleaned = cleaned[:-3]
        low = cleaned.lower()
        if low in self._rel_no_ext_to_path:
            return self._rel_no_ext_to_path[low]
        base = cleaned.rsplit("/", 1)[-1].lower()
        if base in self._stem_to_path:
            return self._stem_to_path[base]
        if base in self._title_to_path:
            return self._title_to_path[base]
        if low in self._title_to_path:
            return self._title_to_path[low]
        return None

    def get_note_meta_map(self) -> dict[str, dict[str, Any]]:
        self.ensure_link_index()
        return self._note_meta_by_path

    def get_outbound_map(self) -> dict[str, list[dict[str, Any]]]:
        self.ensure_link_index()
        return self._outbound_by_path

    def get_inbound_map(self) -> dict[str, list[dict[str, Any]]]:
        self.ensure_link_index()
        return self._inbound_by_path

    def read_note(self, rel_path: str) -> dict[str, Any]:
        abs_path = config.resolve_vault_path(rel_path, must_exist=True, allowed_extensions={".md"})
        if not abs_path.is_file():
            raise ValueError(f"Not a file: {rel_path}")
        rel = config.to_rel_posix(abs_path)
        self.ensure_link_index()

        raw = abs_path.read_text(encoding="utf-8", errors="replace")
        fm, body, has_fm = parse_frontmatter(raw)
        title = str(fm.get("title") or abs_path.stem).strip()
        cat = str(fm.get("category") or "").strip()
        if cat not in config.STANDARD_CATEGORIES:
            cat = config.infer_category(rel)
        tags = normalize_tags(fm, body)
        headings = extract_headings(body)
        outgoing_raw = extract_wikilinks(body)
        outgoing: list[dict[str, Any]] = []
        for lk in outgoing_raw:
            ext = Path(lk["target"]).suffix.lower()
            is_asset = lk["embed"] and ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".pdf")
            resolved = None if is_asset else self.resolve_wikilink_target(lk["target"])
            resolved_title = self._note_meta_by_path.get(resolved, {}).get("title") if resolved else None
            outgoing.append({**lk, "is_asset": is_asset, "resolved_path": resolved, "resolved_title": resolved_title})

        backlinks = self._inbound_by_path.get(rel, [])
        stat = abs_path.stat()
        words = len(re.findall(r"\S+", body))
        chars = len(body)
        schema_issues: list[str] = []
        if not abs_path.name.startswith("_"):
            if not fm.get("title"):
                schema_issues.append("missing_title")
            if not fm.get("category"):
                schema_issues.append("missing_category")
            if not fm.get("tags"):
                schema_issues.append("missing_tags")
            if not re.search(r">\s*\[!ABSTRACT\]", body, re.IGNORECASE):
                schema_issues.append("missing_abstract")

        return {
            "path": rel,
            "name": abs_path.name,
            "stem": abs_path.stem,
            "title": title,
            "category": cat,
            "color": config.CATEGORY_COLORS.get(cat, "#737373"),
            "tags": tags,
            "summary": extract_summary(fm, body),
            "frontmatter": fm,
            "has_frontmatter": has_fm,
            "content": raw,
            "body": body,
            "headings": headings,
            "outgoing": outgoing,
            "backlinks": backlinks,
            "word_count": words,
            "char_count": chars,
            "mtime": stat.st_mtime,
            "mtime_str": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
            "schema_issues": schema_issues,
        }

    # --- File Recovery Snapshots (stored outside vault) ---
    def _recovery_bucket(self, rel_path: str) -> Path:
        digest = hashlib.sha256(rel_path.lower().encode("utf-8")).hexdigest()[:16]
        bucket = config.RECOVERY_DIR / digest
        bucket.mkdir(parents=True, exist_ok=True)
        return bucket

    def record_recovery_snapshot(self, rel_path: str, content: str, force: bool = False) -> str | None:
        now = time.time()
        last = self._last_snapshot_ts.get(rel_path, 0.0)
        if not force and (now - last) < 30.0:
            return None
        try:
            bucket = self._recovery_bucket(rel_path)
            ts_str = datetime.fromtimestamp(now).strftime("%Y%m%d_%H%M%S_%f")[:19]
            snap_id = f"{bucket.name}/{ts_str}"
            snap_file = bucket / f"{ts_str}.json"
            payload = {
                "id": snap_id,
                "path": rel_path,
                "timestamp": now,
                "timestamp_str": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
                "size": len(content),
                "content": content,
            }
            snap_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            self._last_snapshot_ts[rel_path] = now
            # Prune to latest 30 snapshots per file
            snaps = sorted(bucket.glob("*.json"))
            for old in snaps[:-30]:
                try:
                    old.unlink()
                except OSError:
                    pass
            return snap_id
        except Exception:
            return None

    def list_recovery_snapshots(self, rel_path: str) -> list[dict[str, Any]]:
        digest = hashlib.sha256(rel_path.lower().encode("utf-8")).hexdigest()[:16]
        bucket = config.RECOVERY_DIR / digest
        if not bucket.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for f in sorted(bucket.glob("*.json"), reverse=True):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                items.append({
                    "id": data["id"],
                    "path": data["path"],
                    "timestamp": data["timestamp"],
                    "timestamp_str": data["timestamp_str"],
                    "size": data["size"],
                })
            except Exception:
                continue
        return items

    def read_recovery_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        if "/" not in snapshot_id or ".." in snapshot_id:
            raise ValueError("Invalid snapshot id")
        bucket_name, stem = snapshot_id.split("/", 1)
        fp = (config.RECOVERY_DIR / bucket_name / f"{stem}.json").resolve()
        try:
            fp.relative_to(config.RECOVERY_DIR)
        except ValueError as exc:
            raise ValueError("Invalid snapshot path") from exc
        if not fp.is_file():
            raise FileNotFoundError(f"Snapshot not found: {snapshot_id}")
        return json.loads(fp.read_text(encoding="utf-8"))

    def restore_recovery_snapshot(self, rel_path: str, snapshot_id: str) -> dict[str, Any]:
        target_abs = config.resolve_vault_path(rel_path, must_exist=False, allowed_extensions={".md"})
        target_rel = config.to_rel_posix(target_abs)
        snap = self.read_recovery_snapshot(snapshot_id)
        snap_rel = str(snap.get("path") or "").replace("\\", "/").lstrip("/")
        if not snap_rel or snap_rel.lower() != target_rel.lower():
            raise PermissionError("Snapshot path mismatch")
        return self.save_note(target_rel, snap["content"], record_recovery=True, force_snapshot=True)

    # --- Unified Document Timeline (Git + past/ + Recovery + Proposals) & Inline Diff ---
    def _list_note_proposals(self, rel_posix: str) -> list[dict[str, Any]]:
        proposals_dir = config.PROPOSALS_DIR
        if not proposals_dir.is_dir():
            return []
        target_low = rel_posix.replace("\\", "/").lstrip("/").lower()
        found: list[dict[str, Any]] = []
        for fp in proposals_dir.glob("*.json"):
            try:
                rec = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            status = str(rec.get("status") or "")
            if status not in ("accepted", "rejected"):
                continue
            rec_path = str(rec.get("path") or "").replace("\\", "/").lstrip("/").lower()
            if rec_path != target_low:
                continue
            found.append(rec)
        return found

    def get_note_timeline(self, rel_path: str) -> dict[str, Any]:
        abs_path = config.resolve_vault_path(rel_path, must_exist=True, allowed_extensions={".md"})
        rel = config.to_rel_posix(abs_path)
        fname = abs_path.name
        events: list[dict[str, Any]] = []

        # 1. Git commit history for this file (with --follow + numstat)
        if (config.VAULT_ROOT / ".git").exists():
            try:
                res = self._run_git(
                    ["log", "--follow", "--numstat", "--format=COMMIT:%h|%aI|%s", "--", rel],
                    timeout=15,
                )
                cur: dict[str, Any] | None = None
                for line in res.stdout.splitlines():
                    if line.startswith("COMMIT:"):
                        if cur:
                            events.append(cur)
                        parts = line[7:].split("|", 2)
                        h = parts[0] if len(parts) > 0 else ""
                        iso = parts[1] if len(parts) > 1 else ""
                        msg = parts[2] if len(parts) > 2 else ""
                        ts = 0.0
                        date_str = iso[:16].replace("T", " ")
                        try:
                            ts = datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
                        except Exception:
                            pass
                        cur = {
                            "id": f"git:{h}",
                            "source": "git",
                            "ref": h,
                            "label": msg or "커밋",
                            "date": date_str,
                            "timestamp": ts,
                            "added": 0,
                            "removed": 0,
                        }
                    elif cur and "\t" in line:
                        cols = line.split("\t", 2)
                        if cols[0].isdigit():
                            cur["added"] += int(cols[0])
                        if cols[1].isdigit():
                            cur["removed"] += int(cols[1])
                if cur:
                    events.append(cur)
            except Exception:
                pass

        # 2. past/ archive snapshots matching this filename
        past_dir = config.VAULT_ROOT / "past"
        if past_dir.is_dir():
            fname_low = fname.lower()
            for pf in sorted(past_dir.glob("*.md"), reverse=True):
                pname = pf.name
                if not (pname.lower().endswith(fname_low) and pname != fname):
                    continue
                stat = pf.stat()
                reason = ""
                try:
                    head = pf.read_text(encoding="utf-8", errors="replace")[:1200]
                    fm, _, _ = parse_frontmatter(head)
                    reason = str(fm.get("archive_reason") or "").strip()
                except OSError:
                    pass
                p_rel = config.to_rel_posix(pf)
                m_date = re.match(r"^(\d{4}-\d{2}-\d{2})", pname)
                date_str = (
                    f"{m_date.group(1)} {datetime.fromtimestamp(stat.st_mtime).strftime('%H:%M')}"
                    if m_date
                    else datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
                )
                events.append({
                    "id": f"past:{p_rel}",
                    "source": "past",
                    "ref": p_rel,
                    "label": reason or "past/ 아카이브 백업",
                    "date": date_str,
                    "timestamp": stat.st_mtime,
                    "size": stat.st_size,
                })

        # 3. File Recovery snapshots
        for s in self.list_recovery_snapshots(rel):
            events.append({
                "id": f"recovery:{s['id']}",
                "source": "recovery",
                "ref": s["id"],
                "label": "자동 저장 스냅샷",
                "date": s["timestamp_str"][:16],
                "timestamp": s["timestamp"],
                "size": s["size"],
            })

        # 4. Decision Audit Trail (accepted/rejected AI proposals)
        for rec in self._list_note_proposals(rel):
            pid = str(rec.get("id") or "")
            if not pid:
                continue
            p_status = str(rec.get("status") or "")
            decided_by = str(rec.get("decided_by") or "")
            if not decided_by:
                decided_by = "auto" if rec.get("auto_approved") else "user"
            user_modified = bool(rec.get("user_modified", False))
            reason = str(rec.get("reason") or "").strip()
            res_note = str(rec.get("resolution_note") or "").strip()
            if p_status == "rejected":
                lbl = f"[AI 거절] {res_note or reason or '제안 거절'}"
            elif user_modified:
                lbl = f"[AI 수정 반영] {res_note or reason or '사용자 수정 후 수락'}"
            elif decided_by == "auto":
                lbl = f"[AI 자동 승인] {reason or res_note or '저위험 자동 승인'}"
            else:
                lbl = f"[AI 수락] {res_note or reason or '제안 수락'}"
            iso_raw = str(rec.get("decided_at") or rec.get("updated_at") or rec.get("created_at") or "")
            date_str = iso_raw[:16].replace("T", " ") if iso_raw else ""
            ts = 0.0
            try:
                if iso_raw:
                    ts = datetime.fromisoformat(iso_raw.replace("Z", "+00:00")).timestamp()
            except Exception:
                pass
            stats = rec.get("stats") if isinstance(rec.get("stats"), dict) else {}
            ue_stats = rec.get("user_edit_stats") if isinstance(rec.get("user_edit_stats"), dict) else {"added": 0, "removed": 0}
            events.append({
                "id": f"proposal:{pid}",
                "source": "proposal",
                "ref": pid,
                "label": lbl,
                "date": date_str,
                "timestamp": ts,
                "added": int(stats.get("added") or 0),
                "removed": int(stats.get("removed") or 0),
                "proposal_status": p_status,
                "decided_by": decided_by,
                "user_modified": user_modified,
                "proposal_source": str(rec.get("source") or "mcp"),
                "reason": reason,
                "resolution_note": res_note,
                "user_edit_stats": {
                    "added": int(ue_stats.get("added") or 0),
                    "removed": int(ue_stats.get("removed") or 0),
                },
            })

        events.sort(key=lambda x: x.get("timestamp", 0.0), reverse=True)
        return {"path": rel, "total": len(events), "events": events}

    def get_note_timeline_diff(self, rel_path: str, source: str, ref: str) -> dict[str, Any]:
        abs_path = config.resolve_vault_path(rel_path, must_exist=True, allowed_extensions={".md"})
        rel = config.to_rel_posix(abs_path)
        current_content = abs_path.read_text(encoding="utf-8", errors="replace")
        snapshot_content = ""
        proposal_audit: dict[str, Any] | None = None

        if source == "git":
            if not re.match(r"^[0-9a-fA-F]{4,40}$", ref):
                raise ValueError("Invalid git commit hash")
            # Try exact path first; fallback to resolving historical path via git log --follow
            show = self._run_git(["show", f"{ref}:{rel}"])
            if show.returncode != 0:
                hist_name = self._run_git(["log", "--follow", "--name-only", "--format=", "-1", ref, "--", rel])
                alt_path = hist_name.stdout.strip().splitlines()[0].strip() if hist_name.stdout.strip() else ""
                if alt_path:
                    config.resolve_vault_path(alt_path, must_exist=False, allowed_extensions={".md"})
                    show = self._run_git(["show", f"{ref}:{alt_path}"])
            if show.returncode != 0:
                raise FileNotFoundError(f"Git snapshot not found for {ref}:{rel}")
            snapshot_content = show.stdout
        elif source == "past":
            p_abs = config.resolve_vault_path(ref, must_exist=True, allowed_extensions={".md"})
            snapshot_content = p_abs.read_text(encoding="utf-8", errors="replace")
        elif source == "recovery":
            snap = self.read_recovery_snapshot(ref)
            snap_rel = str(snap.get("path") or "").replace("\\", "/").lstrip("/")
            if not snap_rel or snap_rel.lower() != rel.lower():
                raise PermissionError("Snapshot path mismatch")
            snapshot_content = snap["content"]
        elif source == "proposal":
            if not re.match(r"^[a-z0-9][a-z0-9_-]{3,80}$", ref):
                raise ValueError("Invalid proposal id")
            prop_dir = config.PROPOSALS_DIR.resolve()
            fp = (prop_dir / f"{ref}.json").resolve()
            try:
                fp.relative_to(prop_dir)
            except ValueError as exc:
                raise ValueError("Invalid proposal path") from exc
            if not fp.is_file():
                raise FileNotFoundError(f"Proposal not found: {ref}")
            rec = json.loads(fp.read_text(encoding="utf-8"))
            rec_rel = str(rec.get("path") or "").replace("\\", "/").lstrip("/")
            if config.is_sensitive_path(rec_rel) or rec_rel.lower() != rel.lower():
                raise PermissionError("Proposal path mismatch or restricted")
            p_status = str(rec.get("status") or "")
            base_content = str(rec.get("base_content") or "")
            proposed_content = str(rec.get("proposed_content") or "")
            final_content = (
                str(rec.get("final_content") or proposed_content)
                if p_status == "accepted"
                else proposed_content
            )
            user_modified = bool(rec.get("user_modified", False)) or (
                p_status == "accepted" and final_content != proposed_content
            )
            ai_diff_calc = compute_unified_diff(
                base_content,
                proposed_content,
                from_label="기존 버전",
                to_label="AI 제안 원안",
            )
            ai_diff_lines = rec.get("diff_lines") if isinstance(rec.get("diff_lines"), list) else ai_diff_calc["diff_lines"]
            ai_stats = rec.get("stats") if isinstance(rec.get("stats"), dict) else ai_diff_calc["stats"]
            if user_modified:
                ue_calc = compute_unified_diff(
                    proposed_content,
                    final_content,
                    from_label="AI 제안 원안",
                    to_label="최종 반영본",
                )
                ue_lines = rec.get("user_edit_diff_lines") if isinstance(rec.get("user_edit_diff_lines"), list) and rec.get("user_edit_diff_lines") else ue_calc["diff_lines"]
                ue_stats = rec.get("user_edit_stats") if isinstance(rec.get("user_edit_stats"), dict) else ue_calc["stats"]
            else:
                ue_lines = []
                ue_stats = {"added": 0, "removed": 0}
            net_calc = compute_unified_diff(
                base_content,
                final_content,
                from_label="기존 버전",
                to_label="최종 반영본",
            )
            decided_by = str(rec.get("decided_by") or "")
            if not decided_by:
                decided_by = "auto" if rec.get("auto_approved") else ("user" if p_status in ("accepted", "rejected") else "")
            snapshot_content = final_content
            proposal_audit = {
                "id": str(rec.get("id") or ref),
                "status": p_status,
                "source": str(rec.get("source") or "mcp"),
                "reason": str(rec.get("reason") or ""),
                "decided_by": decided_by,
                "decided_at": str(rec.get("decided_at") or rec.get("updated_at") or ""),
                "resolution_note": str(rec.get("resolution_note") or ""),
                "user_modified": user_modified,
                "base_content": base_content,
                "proposed_content": proposed_content,
                "final_content": final_content,
                "ai_diff_lines": ai_diff_lines,
                "ai_stats": ai_stats,
                "user_edit_diff_lines": ue_lines,
                "user_edit_stats": ue_stats,
                "net_diff_lines": net_calc["diff_lines"],
                "net_stats": net_calc["stats"],
            }
        else:
            raise ValueError(f"Unsupported timeline source: {source}")

        diff = compute_unified_diff(
            snapshot_content,
            current_content,
            from_label=f"{source}:{ref}",
            to_label="현재 버전",
        )
        out: dict[str, Any] = {
            "path": rel,
            "source": source,
            "ref": ref,
            "snapshot_content": snapshot_content,
            "current_content": current_content,
            "diff_lines": diff["diff_lines"],
            "truncated": diff["truncated"],
            "stats": diff["stats"],
        }
        if proposal_audit is not None:
            out["proposal_audit"] = proposal_audit
        return out

    # --- CRUD ---
    def save_note(
        self,
        rel_path: str,
        content: str,
        record_recovery: bool = True,
        force_snapshot: bool = False,
    ) -> dict[str, Any]:
        abs_path = config.resolve_vault_path(rel_path, must_exist=False)
        if abs_path.suffix.lower() != ".md":
            raise ValueError("Only markdown files can be saved")
        if config.is_sensitive_name(abs_path.name):
            raise PermissionError("Sensitive file write blocked")
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        rel = config.to_rel_posix(abs_path)

        if record_recovery and abs_path.is_file():
            prev = abs_path.read_text(encoding="utf-8", errors="replace")
            if prev != content:
                self.record_recovery_snapshot(rel, prev, force=force_snapshot)

        # Atomic write
        tmp = abs_path.with_suffix(abs_path.suffix + ".tmp_stratum")
        tmp.write_text(content, encoding="utf-8", newline="\n")
        os.replace(tmp, abs_path)

        stat = abs_path.stat()
        graph_dirty = self.update_note_in_index(rel, content, stat.st_mtime)
        return {
            "ok": True,
            "path": rel,
            "mtime": stat.st_mtime,
            "mtime_ns": int(stat.st_mtime_ns),
            "mtime_str": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
            "size": stat.st_size,
            "graph_dirty": graph_dirty,
        }

    def create_note(self, rel_path: str, content: str = "") -> dict[str, Any]:
        cleaned = rel_path.replace("\\", "/").strip()
        if not cleaned.lower().endswith(".md"):
            cleaned += ".md"
        abs_path = config.resolve_vault_path(cleaned, must_exist=False)
        if abs_path.exists():
            raise FileExistsError(f"Already exists: {cleaned}")
        if not content:
            cat = config.infer_category(cleaned)
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            content = (
                f"---\n"
                f'title: "{abs_path.stem}"\n'
                f'category: "{cat}"\n'
                f"tags: []\n"
                f'created: "{now_str}"\n'
                f"---\n\n"
                f"> [!ABSTRACT] 핵심 요약\n"
                f"> \n\n"
            )
        return self.save_note(cleaned, content, record_recovery=False)

    def create_folder(self, rel_path: str) -> dict[str, Any]:
        abs_path = config.resolve_vault_path(rel_path, must_exist=False)
        abs_path.mkdir(parents=True, exist_ok=True)
        return {"ok": True, "path": config.to_rel_posix(abs_path)}

    def delete_entry(self, rel_path: str) -> dict[str, Any]:
        abs_path = config.resolve_vault_path(rel_path, must_exist=True)
        if not abs_path.is_file():
            raise ValueError("Only files can be deleted with this endpoint")
        rel_posix = config.to_rel_posix(abs_path)
        if abs_path.suffix.lower() == ".md":
            try:
                raw = abs_path.read_text(encoding="utf-8", errors="replace")
                self.record_recovery_snapshot(rel_posix, raw, force=True)
            except OSError:
                pass
        trash_dir = config.VAULT_ROOT / ".trash"
        trash_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = trash_dir / f"{stamp}_{abs_path.name}"
        idx = 1
        while dest.exists():
            dest = trash_dir / f"{stamp}_{idx}_{abs_path.name}"
            idx += 1
        shutil.move(str(abs_path), str(dest))
        self.invalidate_index()
        return {"ok": True, "deleted_path": rel_posix, "trash_name": dest.name}

    def rename_entry(self, old_rel: str, new_rel: str, update_links: bool = True) -> dict[str, Any]:
        old_abs = config.resolve_vault_path(old_rel, must_exist=True)
        new_clean = new_rel.replace("\\", "/").strip()
        if old_abs.is_file() and old_abs.suffix.lower() == ".md" and not new_clean.lower().endswith(".md"):
            new_clean += ".md"
        new_abs = config.resolve_vault_path(new_clean, must_exist=False)
        if new_abs.exists():
            raise FileExistsError(f"Target already exists: {new_clean}")

        old_posix = config.to_rel_posix(old_abs)
        old_stem = old_abs.stem
        is_md = old_abs.is_file() and old_abs.suffix.lower() == ".md"

        new_abs.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old_abs), str(new_abs))
        new_posix = config.to_rel_posix(new_abs)
        new_stem = new_abs.stem

        updated_files: list[str] = []
        if is_md and update_links and old_stem != new_stem:
            updated_files = self._rewrite_wikilinks(old_posix, old_stem, new_posix, new_stem)

        updated_proposals = self._relink_proposals_on_rename(old_posix, new_posix, is_folder=new_abs.is_dir())

        self.invalidate_index()
        return {
            "ok": True,
            "old_path": old_posix,
            "new_path": new_posix,
            "updated_links_files": updated_files,
            "updated_proposals_count": updated_proposals,
        }

    def _relink_proposals_on_rename(self, old_posix: str, new_posix: str, is_folder: bool = False) -> int:
        proposals_dir = config.PROPOSALS_DIR
        if not proposals_dir.is_dir():
            return 0
        old_norm = old_posix.replace("\\", "/").strip("/")
        new_norm = new_posix.replace("\\", "/").strip("/")
        old_low = old_norm.lower()
        updated_count = 0
        backup_dir = config.PROPOSALS_BACKUP_DIR
        explicit_env = bool(os.environ.get("STRATUM_PROPOSALS_BACKUP_DIR", "").strip())

        for fp in proposals_dir.glob("*.json"):
            try:
                rec = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            cur_path = str(rec.get("path") or "").replace("\\", "/").strip("/")
            cur_low = cur_path.lower()
            next_path = ""
            if not is_folder and cur_low == old_low:
                next_path = new_norm
            elif is_folder and cur_low.startswith(old_low + "/"):
                next_path = new_norm + cur_path[len(old_norm):]
            if not next_path or next_path == cur_path:
                continue

            prev_list = list(rec.get("previous_paths") or [])
            if cur_path not in prev_list:
                prev_list.append(cur_path)
            rec["previous_paths"] = prev_list
            rec["path"] = next_path
            raw_json = json.dumps(rec, ensure_ascii=False, indent=2)
            try:
                tmp = fp.with_suffix(fp.suffix + ".tmp_stratum")
                tmp.write_text(raw_json, encoding="utf-8", newline="\n")
                os.replace(tmp, fp)
                updated_count += 1
                if explicit_env or os.name != "nt" or (backup_dir.drive and Path(backup_dir.drive + "\\").exists()):
                    backup_dir.mkdir(parents=True, exist_ok=True)
                    b_dest = (backup_dir / fp.name).resolve()
                    b_tmp = b_dest.with_suffix(b_dest.suffix + ".tmp_stratum")
                    b_tmp.write_text(raw_json, encoding="utf-8", newline="\n")
                    os.replace(b_tmp, b_dest)
            except Exception:
                continue
        return updated_count

    def _rewrite_wikilinks(self, old_posix: str, old_stem: str, new_posix: str, new_stem: str) -> list[str]:
        old_no_ext = old_posix[:-3] if old_posix.lower().endswith(".md") else old_posix
        new_no_ext = new_posix[:-3] if new_posix.lower().endswith(".md") else new_posix
        updated: list[str] = []

        for fp in self.iter_vault_files(include_past=False, markdown_only=True):
            try:
                raw = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if old_stem.lower() not in raw.lower() and old_no_ext.lower() not in raw.lower():
                continue

            changed = False
            out_lines: list[str] = []
            in_fence = False
            fence_char = ""

            for line in raw.splitlines(keepends=True):
                stripped = line.lstrip()
                if stripped.startswith("```") or stripped.startswith("~~~"):
                    ch = stripped[:3]
                    if not in_fence:
                        in_fence = True
                        fence_char = ch
                    elif ch == fence_char:
                        in_fence = False
                    out_lines.append(line)
                    continue
                if in_fence:
                    out_lines.append(line)
                    continue

                def _replace(match: re.Match[str]) -> str:
                    nonlocal changed
                    bang = match.group(1)
                    inner = match.group(2)
                    alias_part = ""
                    left = inner
                    if "|" in inner:
                        left, alias_txt = inner.split("|", 1)
                        alias_part = "|" + alias_txt
                    heading_part = ""
                    target = left
                    if "#" in left:
                        target, heading_txt = left.split("#", 1)
                        heading_part = "#" + heading_txt
                    t_norm = target.strip().replace("\\", "/")
                    t_cmp = t_norm[:-3] if t_norm.lower().endswith(".md") else t_norm
                    if t_cmp.lower() == old_stem.lower():
                        changed = True
                        return f"{bang}[[{new_stem}{heading_part}{alias_part}]]"
                    if t_cmp.lower() == old_no_ext.lower():
                        changed = True
                        return f"{bang}[[{new_no_ext}{heading_part}{alias_part}]]"
                    return match.group(0)

                out_lines.append(WIKILINK_RE.sub(_replace, line))

            if changed:
                new_text = "".join(out_lines)
                rel = config.to_rel_posix(fp)
                self.record_recovery_snapshot(rel, raw, force=True)
                tmp = fp.with_suffix(fp.suffix + ".tmp_stratum")
                tmp.write_text(new_text, encoding="utf-8", newline="\n")
                os.replace(tmp, fp)
                updated.append(rel)
        return updated

    def archive_to_past(self, rel_path: str, reason: str = "", mode: str = "snapshot") -> dict[str, Any]:
        src = config.resolve_vault_path(rel_path, must_exist=True)
        if not src.is_file():
            raise ValueError("Only files can be archived")
        date_prefix = datetime.now().strftime("%Y-%m-%d")
        past_dir = config.VAULT_ROOT / "past"
        past_dir.mkdir(parents=True, exist_ok=True)
        base_name = f"{date_prefix}_{src.name}"
        dest = past_dir / base_name
        counter = 1
        while dest.exists():
            dest = past_dir / f"{date_prefix}_{counter}_{src.name}"
            counter += 1

        if src.suffix.lower() == ".md":
            content = src.read_text(encoding="utf-8", errors="replace")
            if reason.strip():
                stamp = f'archived_at: "{datetime.now().strftime("%Y-%m-%d %H:%M")}"\narchive_reason: "{reason.strip().replace(chr(34), chr(39))}"\n'
                m = FRONTMATTER_RE.match(content)
                if m:
                    content = f"---\n{m.group(1).rstrip()}\n{stamp}---\n{content[m.end():]}"
                else:
                    content = f"---\n{stamp}---\n\n{content}"
            dest.write_text(content, encoding="utf-8", newline="\n")
        else:
            shutil.copy2(str(src), str(dest))

        if mode == "move":
            src.unlink()
            self.invalidate_index()

        return {
            "ok": True,
            "mode": mode,
            "source_path": config.to_rel_posix(src),
            "archive_path": config.to_rel_posix(dest),
        }

    # --- Aggregations ---
    def get_all_tags(self) -> list[dict[str, Any]]:
        self.ensure_link_index()
        counts: Counter[str] = Counter()
        display: dict[str, str] = {}
        for rel, meta in self._note_meta_by_path.items():
            if meta["is_meta"]:
                continue
            for tag in meta["tags"]:
                low = tag.lower()
                display.setdefault(low, tag)
                counts[low] += 1
        return [
            {"tag": display[k], "count": v}
            for k, v in counts.most_common()
        ]

    def get_all_properties(self) -> list[dict[str, Any]]:
        self.ensure_link_index()
        counts: Counter[str] = Counter()
        samples: dict[str, list[str]] = defaultdict(list)
        for meta in self._note_meta_by_path.values():
            if meta["is_meta"]:
                continue
            for k, v in (meta.get("frontmatter") or {}).items():
                counts[k] += 1
                if len(samples[k]) < 6:
                    s = ", ".join(str(x) for x in v[:3]) if isinstance(v, list) else str(v)
                    if s and s not in samples[k]:
                        samples[k].append(s[:50])
        return [
            {"key": k, "count": v, "samples": samples[k]}
            for k, v in counts.most_common()
        ]

    # --- Git ---
    def _run_git(self, args: list[str], timeout: int = 15) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-c", "core.quotepath=false", *args],
            cwd=str(config.VAULT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )

    def git_status(self) -> dict[str, Any]:
        if not (config.VAULT_ROOT / ".git").exists():
            return {"is_repo": False, "changes": [], "branch": "", "last_commit": ""}
        try:
            st = self._run_git(["status", "--porcelain"])
            changes = []
            for line in st.stdout.splitlines():
                if len(line) >= 3:
                    changes.append({"status": line[:2].strip(), "path": line[3:].strip()})
            br = self._run_git(["rev-parse", "--abbrev-ref", "HEAD"])
            log = self._run_git(["log", "-1", "--format=%h | %ad | %s", "--date=short"])
            return {
                "is_repo": True,
                "branch": br.stdout.strip(),
                "last_commit": log.stdout.strip(),
                "changes": changes,
                "change_count": len(changes),
            }
        except Exception as exc:
            return {"is_repo": True, "error": str(exc), "changes": [], "change_count": 0}

    def git_commit(self, message: str) -> dict[str, Any]:
        msg = (message or "").strip() or f"stratum snapshot {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        if not (config.VAULT_ROOT / ".git").exists():
            return {"ok": False, "error": "Not a git repository"}
        try:
            add = self._run_git(["add", "-A"])
            if add.returncode != 0:
                return {"ok": False, "error": add.stderr.strip()}
            commit = self._run_git(["commit", "-m", msg])
            out = (commit.stdout + "\n" + commit.stderr).strip()
            if commit.returncode != 0 and "nothing to commit" not in out.lower():
                return {"ok": False, "error": out}
            return {"ok": True, "message": msg, "output": out}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


class VaultWatcher:
    """Native OS file watcher (watchdog) with debouncing and automatic polling fallback."""

    def __init__(
        self,
        vault: VaultService,
        interval: float = 1.5,
        on_change: Callable[[], None] | None = None,
        debounce_sec: float = 0.15,
    ) -> None:
        self.vault = vault
        self.interval = interval
        self._on_change = on_change
        self._debounce_sec = max(0.05, float(debounce_sec))
        self.mode: str = "polling"
        self._subscribers: list[asyncio.Queue[dict[str, Any]]] = []
        self._snapshot: dict[str, int] = {}
        self._internal_mtimes: dict[str, int] = {}
        self._lock = threading.Lock()
        self._hide_sub_cache: tuple[str, int, int, bool] = ("", -1, -1, False)
        self._task: asyncio.Task[None] | None = None
        self._observer: Any | None = None
        self._loop_ref: asyncio.AbstractEventLoop | None = None
        self._pending_added: set[str] = set()
        self._pending_modified: set[str] = set()
        self._pending_removed: set[str] = set()
        self._debounce_handle: asyncio.TimerHandle | None = None

    def mark_internal_mtime(self, rel_path: str, mtime_ns: int) -> None:
        norm = (rel_path or "").replace("\\", "/").lstrip("/")
        if not norm:
            return
        with self._lock:
            self._internal_mtimes[norm] = int(mtime_ns)

    def _get_hide_sub_cached(self, vault_root: Path) -> bool:
        obs_dir = vault_root / ".obsidian"
        app_file = obs_dir / "appearance.json"
        snip_file = obs_dir / "snippets" / "hide-subnotes.css"
        try:
            app_mtime = int(app_file.stat().st_mtime_ns) if app_file.is_file() else -1
        except OSError:
            app_mtime = -1
        try:
            snip_mtime = int(snip_file.stat().st_mtime_ns) if snip_file.is_file() else -1
        except OSError:
            snip_mtime = -1
        root_str = str(vault_root)
        c_root, c_app, c_snip, c_val = self._hide_sub_cache
        if c_root == root_str and c_app == app_mtime and c_snip == snip_mtime:
            return c_val
        hide_sub = False
        if app_mtime >= 0:
            appearance_cfg = _read_json_safe(app_file)
            enabled = appearance_cfg.get("enabledCssSnippets", [])
            if isinstance(enabled, list) and "hide-subnotes" in enabled:
                hide_sub = True
        if not hide_sub and snip_mtime >= 0:
            hide_sub = True
        self._hide_sub_cache = (root_str, app_mtime, snip_mtime, hide_sub)
        return hide_sub

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        if q in self._subscribers:
            self._subscribers.remove(q)

    def broadcast(self, event: str, data: dict[str, Any]) -> None:
        msg = {"event": event, "data": json.dumps(data, ensure_ascii=False)}
        for q in list(self._subscribers):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass

    def _normalize_watch_rel(self, raw_path: str) -> str | None:
        if not raw_path:
            return None
        vault_root = config.VAULT_ROOT
        try:
            root_resolved = vault_root.resolve()
            cand_resolved = Path(raw_path).resolve()
            rel_path = cand_resolved.relative_to(root_resolved)
        except (OSError, ValueError):
            return None
        parts = rel_path.parts
        if not parts:
            return None
        skip_dirs = config.get_skip_dirs()
        hide_sub = self._get_hide_sub_cached(vault_root)
        for seg in parts:
            if not seg or seg.startswith("."):
                return None
        for dir_seg in parts[:-1]:
            if dir_seg in skip_dirs or dir_seg == "past":
                return None
            if hide_sub and "_sub" in dir_seg.lower():
                return None
        filename = parts[-1]
        dot = filename.rfind(".")
        if dot < 0:
            return None
        ext = filename[dot:].lower()
        if ext not in config.SUPPORTED_EXTENSIONS:
            return None
        rel = rel_path.as_posix()
        if config.is_sensitive_path(rel):
            return None
        return rel

    def _record_native_event(self, kind: str, raw_path: str) -> None:
        rel = self._normalize_watch_rel(raw_path)
        if not rel:
            return
        with self._lock:
            if kind == "added":
                self._pending_added.add(rel)
            elif kind == "modified":
                self._pending_modified.add(rel)
            elif kind == "removed":
                self._pending_removed.add(rel)
            else:
                return
        loop = self._loop_ref
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._schedule_native_flush)
            except RuntimeError:
                pass

    def _schedule_native_flush(self) -> None:
        loop = self._loop_ref
        if loop is None or loop.is_closed():
            return
        if self._debounce_handle is not None:
            self._debounce_handle.cancel()
        self._debounce_handle = loop.call_later(self._debounce_sec, self._flush_native_events)

    def _emit_external_changes(self, added: list[str], removed: list[str], modified: list[str]) -> None:
        if not added and not removed and not modified:
            return
        self.vault.invalidate_index()
        if self._on_change is not None:
            try:
                self._on_change()
            except Exception:
                pass
        self.broadcast(
            "vault_changed",
            {"added": added[:20], "removed": removed[:20], "modified": modified[:20], "ts": time.time()},
        )

    def _flush_native_events(self) -> None:
        self._debounce_handle = None
        with self._lock:
            raw_added = self._pending_added
            raw_modified = self._pending_modified
            raw_removed = self._pending_removed
            self._pending_added = set()
            self._pending_modified = set()
            self._pending_removed = set()

        if not raw_added and not raw_modified and not raw_removed:
            return

        vault_root = config.VAULT_ROOT
        added_set: set[str] = set()
        modified_set: set[str] = set()
        removed_set: set[str] = set()

        all_paths = raw_added | raw_modified | raw_removed
        for rel in all_paths:
            full_path = vault_root / rel
            exists = full_path.is_file()
            if not exists:
                if rel in raw_removed or rel in raw_modified:
                    removed_set.add(rel)
                continue
            if rel in raw_added:
                added_set.add(rel)
            elif rel in raw_modified:
                modified_set.add(rel)
            elif rel in raw_removed:
                # Re-created or atomically replaced before debounce fired.
                modified_set.add(rel)

        with self._lock:
            if self._internal_mtimes:
                ext_added: list[str] = []
                for rel in sorted(added_set):
                    try:
                        mtime_ns = int((vault_root / rel).stat().st_mtime_ns)
                    except OSError:
                        continue
                    if self._internal_mtimes.get(rel) == mtime_ns:
                        self._internal_mtimes.pop(rel, None)
                    else:
                        ext_added.append(rel)
                ext_modified: list[str] = []
                for rel in sorted(modified_set):
                    try:
                        mtime_ns = int((vault_root / rel).stat().st_mtime_ns)
                    except OSError:
                        continue
                    if self._internal_mtimes.get(rel) == mtime_ns:
                        self._internal_mtimes.pop(rel, None)
                    else:
                        ext_modified.append(rel)
                added = ext_added
                modified = ext_modified
            else:
                added = sorted(added_set)
                modified = sorted(modified_set)

        removed = sorted(removed_set)
        self._emit_external_changes(added, removed, modified)

    def _start_native_observer(self) -> bool:
        mode_pref = os.environ.get("STRATUM_WATCHER_MODE", "auto").strip().lower()
        if mode_pref == "polling":
            return False
        vault_root = config.VAULT_ROOT
        if not vault_root.is_dir():
            return False
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except ImportError:
            logger.info("watchdog is not installed; using polling VaultWatcher")
            return False

        watcher_ref = self

        class _StratumEventHandler(FileSystemEventHandler):
            def on_created(self, event: Any) -> None:
                if not getattr(event, "is_directory", False):
                    watcher_ref._record_native_event("added", os.fsdecode(event.src_path))

            def on_modified(self, event: Any) -> None:
                if not getattr(event, "is_directory", False):
                    watcher_ref._record_native_event("modified", os.fsdecode(event.src_path))

            def on_deleted(self, event: Any) -> None:
                if not getattr(event, "is_directory", False):
                    watcher_ref._record_native_event("removed", os.fsdecode(event.src_path))

            def on_moved(self, event: Any) -> None:
                if not getattr(event, "is_directory", False):
                    watcher_ref._record_native_event("removed", os.fsdecode(event.src_path))
                    watcher_ref._record_native_event("added", os.fsdecode(event.dest_path))

        observer: Any | None = None
        try:
            observer = Observer()
            observer.schedule(_StratumEventHandler(), str(vault_root), recursive=True)
            observer.start()
        except Exception as exc:
            logger.warning("Failed to start native watchdog observer; falling back to polling: %s", exc)
            if observer is not None:
                try:
                    observer.stop()
                    observer.join(timeout=1.0)
                except Exception:
                    pass
            return False

        self._observer = observer
        self.mode = "native"
        return True

    def _scan_mtimes(self) -> dict[str, int]:
        vault_root = config.VAULT_ROOT
        if not vault_root.exists():
            return {}
        hide_sub = self._get_hide_sub_cached(vault_root)
        skip_dirs = config.get_skip_dirs()
        supported = config.SUPPORTED_EXTENSIONS
        snap: dict[str, int] = {}

        def _scan_dir(base: str, prefix: str) -> None:
            try:
                with os.scandir(base) as it:
                    for entry in it:
                        name = entry.name
                        if name.startswith("."):
                            continue
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if name in skip_dirs or name == "past":
                                    continue
                                if hide_sub and "_sub" in name.lower():
                                    continue
                                if config.is_sensitive_path(name):
                                    continue
                                rel_dir = f"{prefix}/{name}" if prefix else name
                                _scan_dir(entry.path, rel_dir)
                            elif entry.is_file(follow_symlinks=False):
                                dot = name.rfind(".")
                                if dot < 0:
                                    continue
                                ext = name[dot:].lower()
                                if ext not in supported:
                                    continue
                                rel = f"{prefix}/{name}" if prefix else name
                                if config.is_sensitive_path(rel):
                                    continue
                                snap[rel] = int(entry.stat(follow_symlinks=False).st_mtime_ns)
                        except OSError:
                            continue
            except OSError:
                return

        _scan_dir(str(vault_root), "")
        return snap

    async def start(self) -> None:
        self._loop_ref = asyncio.get_running_loop()
        if self._start_native_observer():
            return
        self.mode = "polling"
        self._task = asyncio.create_task(self._init_and_loop())

    async def _init_and_loop(self) -> None:
        try:
            self._snapshot = await asyncio.to_thread(self._scan_mtimes)
        except Exception:
            self._snapshot = {}
        await self._loop()

    async def stop(self) -> None:
        if self._debounce_handle is not None:
            self._debounce_handle.cancel()
            self._debounce_handle = None
        if self._observer is not None:
            obs = self._observer
            self._observer = None
            try:
                obs.stop()
                await asyncio.to_thread(obs.join, 2.0)
            except Exception:
                pass
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        with self._lock:
            self._pending_added.clear()
            self._pending_modified.clear()
            self._pending_removed.clear()
        self._loop_ref = None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            try:
                cur = await asyncio.to_thread(self._scan_mtimes)
                if cur != self._snapshot:
                    added = sorted(set(cur) - set(self._snapshot))
                    removed = sorted(set(self._snapshot) - set(cur))
                    modified = sorted(k for k in (set(cur) & set(self._snapshot)) if cur[k] != self._snapshot[k])
                    self._snapshot = cur

                    with self._lock:
                        if self._internal_mtimes:
                            ext_added = []
                            for k in added:
                                if self._internal_mtimes.get(k) == cur[k]:
                                    self._internal_mtimes.pop(k, None)
                                else:
                                    ext_added.append(k)
                            ext_modified = []
                            for k in modified:
                                if self._internal_mtimes.get(k) == cur[k]:
                                    self._internal_mtimes.pop(k, None)
                                else:
                                    ext_modified.append(k)
                            added = ext_added
                            modified = ext_modified

                    self._emit_external_changes(added, removed, modified)
            except Exception:
                pass
