"""Pure-Python / optional-NumPy local IR utilities for Stratum's Zero-Model semantic search.

Provides:
- Lightweight Korean particle/ending normalization and mixed-language tokenization
- Markdown heading-based section splitting with accurate 1-indexed line numbers
- Automatic bidirectional vault alias / abbreviation extraction (frontmatter, wikilinks, bilingual glosses)
- Deterministic Feature-Hashed TF-IDF + Randomized SVD Section LSA engine (with O(1) folding-in)
- Weighted 2-Hop Graph Personalized PageRank (wikilinks + rare-tag co-occurrence) + bridge paths

License profile: 100% stdlib + optional NumPy (BSD-3-Clause). Zero neural model downloads.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import zlib
from collections import Counter, defaultdict, deque
from typing import Any

# Ordered longest-first so compound particles/endings strip cleanly in one pass.
_KO_SUFFIXES: tuple[str, ...] = (
    "에서는",
    "으로는",
    "에게는",
    "까지는",
    "부터는",
    "처럼은",
    "에서도",
    "으로도",
    "에게도",
    "까지도",
    "부터도",
    "에서는",
    "에서",
    "으로",
    "에게",
    "까지",
    "부터",
    "처럼",
    "보다",
    "마저",
    "조차",
    "했다",
    "한다",
    "하는",
    "되는",
    "된다",
    "됐다",
    "하며",
    "하고",
    "해서",
    "되어",
    "에는",
    "에도",
    "와는",
    "과는",
    "이나",
    "이며",
    "이고",
    "이다",
    "은",
    "는",
    "이",
    "가",
    "을",
    "를",
    "의",
    "에",
    "와",
    "과",
    "도",
    "로",
    "만",
)

# Deduplicate while preserving longest-first order
_KO_SUFFIXES = tuple(dict.fromkeys(_KO_SUFFIXES))
_KO_SUFFIX_ALT = "|".join(re.escape(s) for s in _KO_SUFFIXES)

_TOKEN_RE = re.compile(r"[0-9A-Za-z가-힣_]+", re.UNICODE)
_DOT_TECH_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:\.[A-Za-z0-9]+)+")
_HANGUL_ONLY_RE = re.compile(r"^[가-힣]+$")
_HANGUL_RUN_RE = re.compile(r"[가-힣]{2,}")
_MIXED_ASCII_KO_RE = re.compile(rf"^([A-Za-z0-9][A-Za-z0-9._-]*?)({_KO_SUFFIX_ALT})$")
_ASCII_WORD_RE = re.compile(r"^[a-z][a-z0-9]{3,}$")
_HAS_HANGUL_RE = re.compile(r"[가-힣]")
_HAS_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
_WIKILINK_PIPE_RE = re.compile(r"(?<!!)\[\[([^\]\r\n]+?)\]\]")
_HEADING_H13_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
_FENCE_BLOCK_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
_INLINE_CODE_RE = re.compile(r"`[^`\r\n]*`")
_PAREN_GLOSS_RE = re.compile(r"\(([^()\r\n]{2,60})\)")
_ACRONYM_RE = re.compile(r"^[A-Z][A-Z0-9-]{1,7}$")
_EDGE_PUNCT_RE = re.compile(r"^[\s`'\".,;:!?/\\|\-\[\]{}()<>·•]+|[\s`'\".,;:!?/\\|\-\[\]{}()<>·•]+$")

_KO_PARTICLE_END_RE = re.compile(r"(?:에서는|으로는|에서|으로|에게|까지|부터|은|는|이|가|을|를|의|에|와|과|도|로)$")
_KO_LEADING_DETERMINERS = frozenset({"이", "그", "저", "본", "해당", "각", "모든", "어떤", "이런", "그런", "저런", "또한", "및"})
_GLOSS_STOPWORDS = frozenset({"etc", "e.g.", "i.e.", "eg", "ie", "vs", "fig", "ref", "note", "todo", "ex", "page", "http", "https"})

# LSA Constants
D_HASH = 4096
MIN_DOCS_FOR_LSA = 6
MIN_SECTIONS_FOR_LSA = 6
MAX_DIMS = 96

# Cached NumPy availability check
_NUMPY_AVAILABLE: bool | None = None


def has_numpy() -> bool:
    """Return True if NumPy can be imported in this environment."""
    global _NUMPY_AVAILABLE
    if _NUMPY_AVAILABLE is not None:
        return _NUMPY_AVAILABLE
    try:
        import numpy  # noqa: F401

        _NUMPY_AVAILABLE = True
    except ImportError:
        _NUMPY_AVAILABLE = False
    return _NUMPY_AVAILABLE


def normalize_ko_token(tok: str) -> str:
    """Conservatively strip common Korean particles/endings from Hangul or mixed tokens."""
    t = (tok or "").strip().lower()
    if not t:
        return ""
    if _HANGUL_ONLY_RE.match(t):
        if len(t) < 3:
            return t
        for sfx in _KO_SUFFIXES:
            if t.endswith(sfx):
                stem = t[: -len(sfx)]
                if len(stem) >= 2:
                    return stem
        return t
    m = _MIXED_ASCII_KO_RE.match(t)
    if m:
        prefix = m.group(1).lower()
        if len(prefix) >= 2:
            return prefix
    return t


def _emit_token_variants(raw_tok: str) -> list[str]:
    out: list[str] = []
    low = raw_tok.lower().strip()
    if not low:
        return out
    out.append(low)
    stem = normalize_ko_token(low)
    if stem and stem != low and len(stem) >= 2:
        out.append(stem)
    if "_" in low:
        for part in low.split("_"):
            if len(part) >= 2:
                out.append(part)
                pstem = normalize_ko_token(part)
                if pstem and pstem != part and len(pstem) >= 2:
                    out.append(pstem)
    return out


def tokenize_for_index(text: str) -> list[str]:
    """Tokenize mixed Korean/English text preserving term frequency and adding normalized stems."""
    if not text:
        return []
    tokens: list[str] = []
    for dm in _DOT_TECH_RE.finditer(text):
        dt = dm.group(0).lower()
        if len(dt) >= 3:
            tokens.append(dt)
    for m in _TOKEN_RE.finditer(text):
        tok = m.group(0)
        tokens.extend(_emit_token_variants(tok))
    return tokens


def expand_query_tokens(query: str) -> list[str]:
    """Return ordered unique list of query tokens, normalized stems, and split sub-parts."""
    if not query:
        return []
    seen: set[str] = set()
    out: list[str] = []

    def _add(val: str) -> None:
        v = val.strip().lower()
        if v and v not in seen:
            seen.add(v)
            out.append(v)

    for dm in _DOT_TECH_RE.finditer(query):
        dt = dm.group(0).lower()
        if len(dt) >= 3:
            _add(dt)
    for m in _TOKEN_RE.finditer(query):
        for variant in _emit_token_variants(m.group(0)):
            _add(variant)
    return out


def normalize_alias_key(text: str) -> str:
    """Normalize an alias lookup key (lowercase, stripped edge punctuation, single spaces)."""
    cleaned = _EDGE_PUNCT_RE.sub("", (text or "").strip().lower())
    return re.sub(r"\s+", " ", cleaned)


def split_markdown_sections(body: str, default_heading: str = "개요") -> list[dict[str, Any]]:
    """Split markdown body into H1/H2/H3 sections with 1-indexed start_line relative to body."""
    if not body or not body.strip():
        return [{"section_idx": 0, "heading": default_heading, "start_line": 1, "text": ""}]

    lines = body.splitlines()
    sections: list[dict[str, Any]] = []
    cur_heading = default_heading
    cur_start = 1
    cur_lines: list[str] = []
    saw_heading = False
    in_fence = False
    fence_char = ""

    def _flush(force: bool = False) -> None:
        text = "\n".join(cur_lines).strip()
        if text or force:
            sections.append(
                {
                    "section_idx": len(sections),
                    "heading": cur_heading,
                    "start_line": cur_start,
                    "text": text,
                }
            )

    for ln, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            ch = stripped[:3]
            if not in_fence:
                in_fence = True
                fence_char = ch
            elif ch == fence_char:
                in_fence = False
            cur_lines.append(line)
            continue

        if not in_fence:
            hm = _HEADING_H13_RE.match(line)
            if hm:
                if saw_heading:
                    _flush(force=True)
                elif any(s.strip() for s in cur_lines):
                    _flush(force=False)
                saw_heading = True
                cur_heading = hm.group(2).strip()[:120] or default_heading
                cur_start = ln
                cur_lines = []
                continue

        cur_lines.append(line)

    if saw_heading or any(s.strip() for s in cur_lines):
        _flush(force=saw_heading)

    if not sections:
        return [{"section_idx": 0, "heading": default_heading, "start_line": 1, "text": body.strip()}]
    return sections


def _is_valid_alias_text(text: str) -> bool:
    t = text.strip()
    if len(t) < 2 or len(t) > 48:
        return False
    low = t.lower()
    if low in _GLOSS_STOPWORDS:
        return False
    if re.fullmatch(r"[\d\s.,:/\-+~%#]+", t):
        return False
    if re.match(r"^(?:p|pp|fig|eq|sec|ch)\.\s*\d", low):
        return False
    if re.match(r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}$", t):
        return False
    return True


def _extract_left_korean_phrase(prefix: str) -> str:
    # Restrict strictly to the segment after clause/sentence punctuation
    seg = re.split(r"[,.;:!?/\\|\[\]{}()<>·•\"'“”‘’]+", prefix)[-1].strip()
    if not seg:
        return ""
    words = seg.split()
    picked: list[str] = []
    for w in reversed(words):
        wc = _EDGE_PUNCT_RE.sub("", w)
        if not wc or not _HAS_HANGUL_RE.search(wc):
            break
        # Stop at an earlier word ending with a particle (but allow particle on the very last word? No, stop!)
        if picked and _KO_PARTICLE_END_RE.search(wc):
            break
        if not picked and wc in _KO_LEADING_DETERMINERS:
            break
        if _KO_PARTICLE_END_RE.search(wc):
            # If the word right before "(" already carries a particle, e.g. "그래프를(Graph)", strip it carefully
            if not picked:
                stem = normalize_ko_token(wc)
                if len(stem) >= 2 and _HAS_HANGUL_RE.search(stem):
                    picked.append(stem)
            break
        picked.append(wc)
        if len(picked) >= 3:
            break
    picked.reverse()
    while picked and picked[0] in _KO_LEADING_DETERMINERS:
        picked.pop(0)
    return " ".join(picked).strip()


def _extract_left_english_phrase(prefix: str) -> str:
    seg = re.split(r"[,.;:!?/\\|\[\]{}()<>·•\"'“”‘’]+", prefix)[-1].strip()
    if not seg:
        return ""
    words = seg.split()
    picked: list[str] = []
    for w in reversed(words):
        wc = _EDGE_PUNCT_RE.sub("", w)
        if not wc or not re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]*", wc):
            break
        picked.append(wc)
        if len(picked) >= 5:
            break
    picked.reverse()
    # Trim leading Korean-context stray English glue words
    while picked and picked[0].lower() in {"the", "a", "an", "in", "on", "of", "for", "and", "or", "to"}:
        picked.pop(0)
    return " ".join(picked).strip()


def extract_term_aliases(
    fm: dict[str, Any],
    body: str,
    title: str,
    stem: str,
) -> list[tuple[str, str, str, str]]:
    """Extract bidirectional (term_norm, alias_norm, alias_display, source) tuples from a note."""
    seen: set[tuple[str, str]] = set()
    results: list[tuple[str, str, str, str]] = []

    def _add_pair(a: str, b: str, source: str) -> None:
        a_clean = _EDGE_PUNCT_RE.sub("", (a or "").strip())
        b_clean = _EDGE_PUNCT_RE.sub("", (b or "").strip())
        if not _is_valid_alias_text(a_clean) or not _is_valid_alias_text(b_clean):
            return
        an = normalize_alias_key(a_clean)
        bn = normalize_alias_key(b_clean)
        if not an or not bn or an == bn:
            return
        if (an, bn) not in seen:
            seen.add((an, bn))
            results.append((an, bn, b_clean, source))
        if (bn, an) not in seen:
            seen.add((bn, an))
            results.append((bn, an, a_clean, source))

    # 1) Frontmatter aliases / alias
    raw_aliases: list[str] = []
    for key in ("aliases", "alias"):
        val = fm.get(key)
        if isinstance(val, list):
            raw_aliases.extend(str(x).strip() for x in val if str(x).strip())
        elif isinstance(val, str):
            raw_aliases.extend(x.strip() for x in val.strip("[]").split(",") if x.strip())

    if raw_aliases:
        stem_clean = re.sub(r"^\[[^\]]+\]\s*", "", stem or "").strip()
        anchors = [x for x in (title, stem, stem_clean) if x]
        for al in raw_aliases:
            for anc in anchors:
                _add_pair(anc, al, "frontmatter")

    clean_body = _INLINE_CODE_RE.sub("", _FENCE_BLOCK_RE.sub("", body or ""))

    # 2) Piped wikilinks [[Target|Alias]] (non-embed)
    for wm in _WIKILINK_PIPE_RE.finditer(clean_body):
        inner = wm.group(1)
        if "|" not in inner:
            continue
        left, alias = inner.split("|", 1)
        target = left.split("#", 1)[0].strip()
        # Strip folder prefix if present
        target_name = target.rsplit("/", 1)[-1].strip()
        alias_clean = alias.strip()
        if 2 <= len(target_name) <= 60 and 2 <= len(alias_clean) <= 60:
            _add_pair(target_name, alias_clean, "wikilink")

    # 3) Bilingual glosses & English acronyms inside parentheses
    for pm in _PAREN_GLOSS_RE.finditer(clean_body):
        inside = pm.group(1).strip()
        if not _is_valid_alias_text(inside):
            continue
        prefix_start = max(0, pm.start() - 80)
        prefix = clean_body[prefix_start : pm.start()]

        in_has_ko = bool(_HAS_HANGUL_RE.search(inside))
        in_has_en = bool(_HAS_ASCII_LETTER_RE.search(inside))

        if in_has_en and not in_has_ko:
            # Case A: 한글(English Term)
            ko_left = _extract_left_korean_phrase(prefix)
            if ko_left and _HAS_HANGUL_RE.search(ko_left):
                _add_pair(ko_left, inside, "gloss")
                continue
            # Case B: English Full Name (ACRONYM)
            if _ACRONYM_RE.match(inside):
                en_left = _extract_left_english_phrase(prefix)
                if en_left and len(en_left.split()) >= 2:
                    initials = "".join(w[0].upper() for w in en_left.split() if w and w[0].isalpha())
                    if len(initials) >= 2 and (inside.startswith(initials[:2]) or initials == inside):
                        _add_pair(en_left, inside, "gloss")
        elif in_has_ko and not in_has_en:
            # Case C: English Term(한글)
            en_left = _extract_left_english_phrase(prefix)
            if en_left and _HAS_ASCII_LETTER_RE.search(en_left):
                _add_pair(en_left, inside, "gloss")

    return results


def _hash_feature(feat: str) -> tuple[int, float]:
    """Deterministic CRC32 signed feature hash into [0, D_HASH)."""
    h = zlib.crc32(feat.encode("utf-8")) & 0xFFFFFFFF
    bucket = h & (D_HASH - 1)
    sign = 1.0 if ((h >> 12) & 1) == 0 else -1.0
    return bucket, sign


def _add_weighted_text_features(counts: dict[str, float], text: str, weight: float) -> None:
    if not text or weight <= 0.0:
        return
    for tok in _TOKEN_RE.finditer(text):
        raw = tok.group(0).lower()
        if not raw:
            continue
        counts[f"w:{raw}"] = counts.get(f"w:{raw}", 0.0) + weight
        stem = normalize_ko_token(raw)
        if stem and stem != raw and len(stem) >= 2:
            counts[f"w:{stem}"] = counts.get(f"w:{stem}", 0.0) + weight * 0.9
        if _ASCII_WORD_RE.match(raw):
            for i in range(len(raw) - 2):
                tri = raw[i : i + 3]
                counts[f"e3:{tri}"] = counts.get(f"e3:{tri}", 0.0) + weight * 0.5
    for dm in _DOT_TECH_RE.finditer(text):
        dt = dm.group(0).lower()
        counts[f"w:{dt}"] = counts.get(f"w:{dt}", 0.0) + weight * 1.1
    for hm in _HANGUL_RUN_RE.finditer(text):
        run = hm.group(0)
        for i in range(len(run) - 1):
            bi = run[i : i + 2]
            counts[f"k2:{bi}"] = counts.get(f"k2:{bi}", 0.0) + weight * 0.6


def _extract_section_feature_vector(
    *,
    title: str,
    heading: str,
    tags: list[str],
    text: str,
    np_mod: Any,
) -> Any:
    counts: dict[str, float] = {}
    _add_weighted_text_features(counts, title, 2.0)
    if heading and heading != "개요":
        _add_weighted_text_features(counts, heading, 1.5)
    for t in tags:
        tl = str(t).strip().lower()
        if tl:
            counts[f"t:{tl}"] = counts.get(f"t:{tl}", 0.0) + 2.0
            _add_weighted_text_features(counts, tl, 0.8)
    for wm in _WIKILINK_PIPE_RE.finditer(text or ""):
        target = wm.group(1).split("|", 1)[0].split("#", 1)[0].rsplit("/", 1)[-1].strip().lower()
        if target:
            counts[f"l:{target}"] = counts.get(f"l:{target}", 0.0) + 1.5
    _add_weighted_text_features(counts, text, 1.0)

    vec = np_mod.zeros(D_HASH, dtype=np_mod.float32)
    for feat, cnt in counts.items():
        if cnt <= 0.0:
            continue
        tf = 1.0 + math.log(cnt)
        bucket, sign = _hash_feature(feat)
        vec[bucket] += sign * tf
    return vec


class LocalLsaEngine:
    """Deterministic Feature-Hashed TF-IDF + Randomized SVD Section LSA Engine."""

    def __init__(self) -> None:
        self._model_cache: tuple[str, int, Any, Any, dict[str, Any]] | None = None
        self._matrix_cache: tuple[
            str,
            int,
            int,
            int,
            Any,
            Any,
            list[str],
            list[str],
            Any,
            list[str],
            Any,
        ] | None = None

    def clear_cache(self) -> None:
        self._model_cache = None
        self._matrix_cache = None

    def _load_model(self, conn: sqlite3.Connection, db_path: str) -> tuple[int, Any, Any, dict[str, Any]] | None:
        if not has_numpy():
            return None
        import numpy as np

        rows = conn.execute("SELECT key, value_blob FROM lsa_model_meta").fetchall()
        if not rows:
            return None
        kv = {str(r["key"]): bytes(r["value_blob"]) for r in rows}
        meta_raw = kv.get("meta_json")
        idf_raw = kv.get("idf")
        proj_raw = kv.get("proj")
        if not meta_raw or not idf_raw or not proj_raw:
            return None
        try:
            meta = json.loads(meta_raw.decode("utf-8"))
            dims = int(meta["dims"])
            d_hash = int(meta["d_hash"])
            if d_hash != D_HASH or dims <= 0:
                return None
            idf = np.frombuffer(idf_raw, dtype=np.float32).copy()
            proj = np.frombuffer(proj_raw, dtype=np.float32).reshape(D_HASH, dims).copy()
            if idf.shape[0] != D_HASH:
                return None
        except Exception:
            return None
        self._model_cache = (db_path, dims, idf, proj, meta)
        return dims, idf, proj, meta

    def has_model(self, conn: sqlite3.Connection) -> bool:
        try:
            row = conn.execute("SELECT 1 FROM lsa_model_meta WHERE key = 'meta_json'").fetchone()
            return row is not None
        except sqlite3.Error:
            return False

    def fit_and_persist(self, conn: sqlite3.Connection, db_path: str) -> bool:
        """Fit Randomized Truncated SVD over all indexed sections and persist float32 BLOBs."""
        if not has_numpy():
            self.clear_cache()
            return False
        import numpy as np

        rows = conn.execute(
            """
            SELECT s.section_id, s.rel_path, s.heading, s.text, s.mtime_ns, n.title, n.tags_json
            FROM note_sections s
            JOIN notes n ON n.rel_path = s.rel_path
            ORDER BY s.section_id
            """
        ).fetchall()

        n_sections = len(rows)
        n_docs = len({str(r["rel_path"]) for r in rows})
        if n_docs < MIN_DOCS_FOR_LSA or n_sections < MIN_SECTIONS_FOR_LSA:
            conn.execute("DELETE FROM section_lsa")
            conn.execute("DELETE FROM lsa_model_meta")
            self.clear_cache()
            return False

        X = np.empty((n_sections, D_HASH), dtype=np.float32)
        sec_ids: list[str] = []
        sec_rels: list[str] = []
        sec_mtimes: list[int] = []
        for i, row in enumerate(rows):
            try:
                tags = json.loads(row["tags_json"] or "[]")
                if not isinstance(tags, list):
                    tags = []
            except Exception:
                tags = []
            X[i] = _extract_section_feature_vector(
                title=str(row["title"] or ""),
                heading=str(row["heading"] or ""),
                tags=tags,
                text=str(row["text"] or ""),
                np_mod=np,
            )
            sec_ids.append(str(row["section_id"]))
            sec_rels.append(str(row["rel_path"]))
            sec_mtimes.append(int(row["mtime_ns"]))

        df = (X != 0.0).sum(axis=0).astype(np.float32)
        idf = (np.log((float(n_sections) + 1.0) / (df + 1.0)) + 1.0).astype(np.float32)
        X *= idf[None, :]
        row_norms = np.linalg.norm(X, axis=1, keepdims=True)
        row_norms[row_norms == 0.0] = 1.0
        X /= row_norms

        k = min(MAX_DIMS, max(2, int(round(n_sections * 0.55))), n_sections - 1, D_HASH)
        p = min(16, max(0, min(n_sections, D_HASH) - k))
        l = k + p

        rng = np.random.default_rng(42)
        omega = rng.standard_normal((D_HASH, l)).astype(np.float32)
        Q, _ = np.linalg.qr(X @ omega, mode="reduced")
        # 2 power iterations sharpen singular spectrum for sparse-like hashed TF-IDF
        for _ in range(2):
            Qz, _ = np.linalg.qr(X.T @ Q, mode="reduced")
            Q, _ = np.linalg.qr(X @ Qz, mode="reduced")
        B = Q.T @ X
        U_b, S, Vt = np.linalg.svd(B, full_matrices=False)
        k_eff = min(k, Vt.shape[0])
        proj = Vt[:k_eff, :].T.astype(np.float32).copy()
        sec_vecs = (Q @ U_b[:, :k_eff] * S[:k_eff][None, :]).astype(np.float32)
        v_norms = np.linalg.norm(sec_vecs, axis=1, keepdims=True)
        v_norms[v_norms == 0.0] = 1.0
        sec_vecs /= v_norms

        meta = {
            "dims": int(k_eff),
            "d_hash": D_HASH,
            "n_sections": int(n_sections),
            "n_docs": int(n_docs),
            "dirty_updates": 0,
        }

        conn.execute("DELETE FROM section_lsa")
        conn.execute("DELETE FROM lsa_model_meta")
        conn.executemany(
            "INSERT INTO lsa_model_meta(key, value_blob) VALUES(?, ?)",
            [
                ("meta_json", json.dumps(meta).encode("utf-8")),
                ("idf", idf.tobytes()),
                ("proj", proj.tobytes()),
            ],
        )
        conn.executemany(
            "INSERT INTO section_lsa(section_id, rel_path, dims, vec_blob, mtime_ns) VALUES(?, ?, ?, ?, ?)",
            [
                (sec_ids[i], sec_rels[i], int(k_eff), sec_vecs[i].astype(np.float32).tobytes(), sec_mtimes[i])
                for i in range(n_sections)
            ],
        )
        self.clear_cache()
        self._model_cache = (db_path, int(k_eff), idf, proj, meta)
        return True

    def fold_in_note(self, conn: sqlite3.Connection, db_path: str, rel_path: str) -> bool:
        """Project a single updated note's sections through the existing SVD basis (O(1)).

        Returns True when accumulated dirty updates exceed the refit threshold (>=10% or 10 notes).
        """
        if not has_numpy():
            return False
        import numpy as np

        model = None
        if self._model_cache is not None and self._model_cache[0] == db_path:
            model = self._model_cache[1:]
        else:
            model = self._load_model(conn, db_path)
        if model is None:
            return False

        dims, idf, proj, meta = model
        conn.execute("DELETE FROM section_lsa WHERE rel_path = ?", (rel_path,))
        rows = conn.execute(
            """
            SELECT s.section_id, s.rel_path, s.heading, s.text, s.mtime_ns, n.title, n.tags_json
            FROM note_sections s
            JOIN notes n ON n.rel_path = s.rel_path
            WHERE s.rel_path = ?
            ORDER BY s.section_idx
            """,
            (rel_path,),
        ).fetchall()

        upserts: list[tuple[str, str, int, bytes, int]] = []
        for row in rows:
            try:
                tags = json.loads(row["tags_json"] or "[]")
                if not isinstance(tags, list):
                    tags = []
            except Exception:
                tags = []
            x = _extract_section_feature_vector(
                title=str(row["title"] or ""),
                heading=str(row["heading"] or ""),
                tags=tags,
                text=str(row["text"] or ""),
                np_mod=np,
            )
            x *= idf
            xn = float(np.linalg.norm(x))
            if xn > 0.0:
                x /= xn
            v = (x @ proj).astype(np.float32)
            vn = float(np.linalg.norm(v))
            if vn > 0.0:
                v /= vn
            upserts.append((str(row["section_id"]), str(row["rel_path"]), int(dims), v.tobytes(), int(row["mtime_ns"])))

        if upserts:
            conn.executemany(
                "INSERT INTO section_lsa(section_id, rel_path, dims, vec_blob, mtime_ns) VALUES(?, ?, ?, ?, ?)",
                upserts,
            )

        dirty = int(meta.get("dirty_updates", 0)) + 1
        meta_next = {**meta, "dirty_updates": dirty}
        conn.execute(
            "INSERT INTO lsa_model_meta(key, value_blob) VALUES('meta_json', ?) "
            "ON CONFLICT(key) DO UPDATE SET value_blob=excluded.value_blob",
            (json.dumps(meta_next).encode("utf-8"),),
        )
        self._matrix_cache = None
        self._model_cache = (db_path, dims, idf, proj, meta_next)
        n_docs = max(1, int(meta_next.get("n_docs", 1)))
        threshold = max(10, int(n_docs * 0.10))
        return dirty >= threshold

    def _ensure_loaded(self, conn: sqlite3.Connection, db_path: str):
        if not has_numpy():
            return None
        import numpy as np

        stat_row = conn.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(MAX(mtime_ns), 0) AS max_m FROM section_lsa"
        ).fetchone()
        cnt = int(stat_row["cnt"]) if stat_row is not None else 0
        max_m = int(stat_row["max_m"]) if stat_row is not None else 0
        if cnt == 0:
            return None

        if self._matrix_cache is not None:
            c_db, c_cnt, c_max = self._matrix_cache[0], self._matrix_cache[1], self._matrix_cache[2]
            if (c_db, c_cnt, c_max) == (db_path, cnt, max_m):
                return self._matrix_cache

        model = self._load_model(conn, db_path)
        if model is None:
            return None
        dims, idf, proj, _ = model

        rows = conn.execute(
            "SELECT section_id, rel_path, dims, vec_blob FROM section_lsa ORDER BY section_id"
        ).fetchall()
        sec_ids: list[str] = []
        sec_rels: list[str] = []
        vecs: list[Any] = []
        for r in rows:
            if int(r["dims"]) != dims:
                continue
            blob = bytes(r["vec_blob"])
            if len(blob) != dims * 4:
                continue
            sec_ids.append(str(r["section_id"]))
            sec_rels.append(str(r["rel_path"]))
            vecs.append(np.frombuffer(blob, dtype=np.float32))
        if not vecs:
            return None
        sec_mat = np.vstack(vecs).astype(np.float32, copy=False)

        # Build per-document mean L2-normalized vectors for fast related-notes lookup
        doc_buckets: dict[str, list[int]] = defaultdict(list)
        for idx, rel in enumerate(sec_rels):
            doc_buckets[rel].append(idx)
        doc_paths = sorted(doc_buckets.keys())
        doc_vecs: list[Any] = []
        for rel in doc_paths:
            idxs = doc_buckets[rel]
            mean_v = sec_mat[idxs].mean(axis=0)
            norm = float(np.linalg.norm(mean_v))
            if norm > 0.0:
                mean_v = mean_v / norm
            doc_vecs.append(mean_v.astype(np.float32))
        doc_mat = np.vstack(doc_vecs) if doc_vecs else None

        self._matrix_cache = (
            db_path,
            cnt,
            max_m,
            dims,
            idf,
            proj,
            sec_ids,
            sec_rels,
            sec_mat,
            doc_paths,
            doc_mat,
        )
        return self._matrix_cache

    def search_sections(
        self,
        conn: sqlite3.Connection,
        db_path: str,
        query_text: str,
        *,
        allowed_paths: set[str] | None = None,
        top_k: int = 50,
        min_sim: float = 0.06,
    ) -> list[tuple[str, float, str]]:
        """Return best-matching (rel_path, sim, section_id) tuples ordered by LSA cosine similarity."""
        loaded = self._ensure_loaded(conn, db_path)
        if loaded is None or not query_text or not query_text.strip():
            return []
        import numpy as np

        _, _, _, _, idf, proj, sec_ids, sec_rels, sec_mat, _, _ = loaded
        q_raw = _extract_section_feature_vector(title="", heading="", tags=[], text=query_text, np_mod=np)
        q_raw *= idf
        qn = float(np.linalg.norm(q_raw))
        if qn <= 0.0:
            return []
        q_raw /= qn
        q_lsa = (q_raw @ proj).astype(np.float32)
        qln = float(np.linalg.norm(q_lsa))
        if qln <= 0.0:
            return []
        q_lsa /= qln

        scores = sec_mat @ q_lsa
        best_by_doc: dict[str, tuple[float, str]] = {}
        for i in range(len(sec_rels)):
            rel = sec_rels[i]
            if allowed_paths is not None and rel not in allowed_paths:
                continue
            sc = float(scores[i])
            if sc < min_sim:
                continue
            prev = best_by_doc.get(rel)
            if prev is None or sc > prev[0]:
                best_by_doc[rel] = (sc, sec_ids[i])

        ranked = [(rel, sim, sid) for rel, (sim, sid) in best_by_doc.items()]
        ranked.sort(key=lambda x: -x[1])
        return ranked[:top_k]

    def get_related_docs(
        self,
        conn: sqlite3.Connection,
        db_path: str,
        rel_path: str,
        *,
        top_k: int = 8,
        min_sim: float = 0.05,
    ) -> list[tuple[float, str]] | None:
        """Return (sim, other_rel_path) list using cached document-level mean LSA vectors."""
        loaded = self._ensure_loaded(conn, db_path)
        if loaded is None:
            return None
        doc_paths: list[str] = loaded[9]
        doc_mat = loaded[10]
        if doc_mat is None or rel_path not in doc_paths:
            return None
        idx = doc_paths.index(rel_path)
        scores = doc_mat @ doc_mat[idx]
        sims: list[tuple[float, str]] = []
        for i, other in enumerate(doc_paths):
            if i == idx:
                continue
            sc = float(scores[i])
            if sc > min_sim:
                sims.append((sc, other))
        sims.sort(key=lambda x: -x[0])
        return sims[:top_k]


def compute_graph_ppr(
    seed_scores: dict[str, float],
    outbound_map: dict[str, list[dict[str, Any]]],
    inbound_map: dict[str, list[dict[str, Any]]],
    meta_map: dict[str, dict[str, Any]],
    *,
    allowed_paths: set[str] | None = None,
    edge_weights: dict[tuple[str, str], float] | None = None,
    alpha: float = 0.55,
    iterations: int = 4,
    max_seeds: int = 8,
    max_results: int = 40,
) -> tuple[list[tuple[str, float]], dict[str, dict[str, Any]]]:
    """Run local 2-Hop Personalized PageRank over wikilinks and rare-tag co-occurrences."""
    if not seed_scores:
        return [], {}

    top_seeds = sorted(
        ((p, sc) for p, sc in seed_scores.items() if sc > 0.0 and p in meta_map),
        key=lambda x: -x[1],
    )[:max_seeds]
    if not top_seeds:
        return [], {}

    total_seed = sum(sc for _, sc in top_seeds) or 1.0
    personalization = {p: sc / total_seed for p, sc in top_seeds}
    seed_set = set(personalization.keys())

    # Index rare tags across non-meta docs (df < 30% of vault, capped at 40 docs per tag)
    total_docs = max(1, sum(1 for m in meta_map.values() if not m.get("is_meta")))
    max_tag_df = max(2, min(40, int(total_docs * 0.30)))
    tag_to_docs: dict[str, list[str]] = defaultdict(list)
    for rel, m in meta_map.items():
        if m.get("is_meta"):
            continue
        for t in m.get("tags", []) or []:
            tl = str(t).strip().lower()
            if tl:
                tag_to_docs[tl].append(rel)
    rare_tags: dict[str, list[str]] = {
        t: docs for t, docs in tag_to_docs.items() if 2 <= len(docs) <= max_tag_df
    }

    def _synapse_mult(a: str, b: str) -> float:
        if not edge_weights:
            return 1.0
        key = (a, b) if a <= b else (b, a)
        w = edge_weights.get(key)
        if w is None:
            return 1.0
        return 0.35 + 1.35 * max(0.0, min(1.0, float(w)))

    def _neighbors(node: str) -> list[tuple[str, float, bool]]:
        # (neighbor_rel, weight, is_wikilink)
        adj: dict[str, tuple[float, bool]] = {}
        for lk in outbound_map.get(node, []):
            dst = lk.get("resolved_path")
            if dst and dst != node and dst in meta_map and not meta_map[dst].get("is_meta"):
                w_out = 1.0 * _synapse_mult(node, dst)
                adj[dst] = (w_out, True)
        for bk in inbound_map.get(node, []):
            src = bk.get("source_path")
            if src and src != node and src in meta_map and not meta_map[src].get("is_meta"):
                w_in = 0.85 * _synapse_mult(node, src)
                prev = adj.get(src)
                if prev is None or prev[0] < w_in:
                    adj[src] = (w_in, True)
        # Rare-tag co-occurrence edges (capped per node to avoid clique explosion)
        node_tags = meta_map.get(node, {}).get("tags", []) or []
        tag_candidates: dict[str, float] = {}
        for t in node_tags:
            tl = str(t).strip().lower()
            docs = rare_tags.get(tl)
            if not docs:
                continue
            w = 0.35 / math.log2(len(docs) + 1.0)
            for other in docs:
                if other == node or other in adj or meta_map.get(other, {}).get("is_meta"):
                    continue
                tag_candidates[other] = tag_candidates.get(other, 0.0) + w
        if tag_candidates:
            for other, w in sorted(tag_candidates.items(), key=lambda x: -x[1])[:12]:
                adj[other] = (min(0.6, w), False)
        return [(dst, w, is_wl) for dst, (w, is_wl) in adj.items()]

    # Build local 2-hop subgraph + BFS shortest bridge paths (preferring wikilinks)
    adj_cache: dict[str, list[tuple[str, float, bool]]] = {}
    depth_map: dict[str, int] = {s: 0 for s in seed_set}
    parent_map: dict[str, tuple[str, bool]] = {}
    q: deque[str] = deque(sorted(seed_set, key=lambda s: -personalization[s]))
    while q:
        cur = q.popleft()
        d = depth_map[cur]
        if d >= 2:
            continue
        nbs = _neighbors(cur)
        adj_cache[cur] = nbs
        # Process wikilink edges first so bridge paths prefer explicit links
        for dst, _, is_wl in sorted(nbs, key=lambda x: (not x[2], -x[1])):
            if dst not in depth_map:
                depth_map[dst] = d + 1
                parent_map[dst] = (cur, is_wl)
                if d + 1 < 2:
                    q.append(dst)

    # Precompute normalized transition weights inside the local subgraph
    local_nodes = set(depth_map.keys())
    transitions: dict[str, list[tuple[str, float]]] = {}
    for u in local_nodes:
        raw_nbs = adj_cache.get(u)
        if raw_nbs is None:
            raw_nbs = _neighbors(u)
            adj_cache[u] = raw_nbs
        valid_nbs = [(dst, w) for dst, w, _ in raw_nbs if dst in local_nodes]
        w_sum = sum(w for _, w in valid_nbs)
        if w_sum > 0.0:
            transitions[u] = [(dst, w / w_sum) for dst, w in valid_nbs]

    # Power iteration Personalized PageRank
    rank: dict[str, float] = dict(personalization)
    for _ in range(max(1, iterations)):
        next_rank: dict[str, float] = {u: (1.0 - alpha) * p for u, p in personalization.items()}
        for src, r_val in rank.items():
            if r_val <= 0.0:
                continue
            outs = transitions.get(src)
            if not outs:
                # Dangling node restarts to personalization vector
                for s, p in personalization.items():
                    next_rank[s] = next_rank.get(s, 0.0) + alpha * r_val * p
                continue
            share = alpha * r_val
            for dst, prob in outs:
                next_rank[dst] = next_rank.get(dst, 0.0) + share * prob
        rank = next_rank

    ranked: list[tuple[str, float]] = []
    bridge_paths: dict[str, dict[str, Any]] = {}
    for node, sc in sorted(rank.items(), key=lambda x: -x[1]):
        if allowed_paths is not None and node not in allowed_paths:
            continue
        if sc <= 1e-5:
            continue
        ranked.append((node, sc))
        hops = depth_map.get(node, 0)
        if hops in (1, 2) and node in parent_map:
            chain = [node]
            cur = node
            while cur in parent_map:
                par, _ = parent_map[cur]
                chain.append(par)
                cur = par
            chain.reverse()
            titles = [str(meta_map.get(p, {}).get("title") or p) for p in chain]
            bridge_paths[node] = {"hops": hops, "nodes": titles}
        if len(ranked) >= max_results:
            break

    return ranked, bridge_paths
