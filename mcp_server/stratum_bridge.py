"""Lightweight stdlib-only bridge connecting Stratum MCP to Stratum (with offline graceful fallback)."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

SENSITIVE_KEYWORDS = (
    "2fa",
    "비밀번호",
    "password",
    "secret",
    "credential",
    "백업_코드",
    "apikey",
    "api_key",
    "api-key",
    "access_token",
    "private_key",
    "id_rsa",
    "id_ed25519",
    "keystore",
)
SENSITIVE_EXACT_OR_EXT = (".env", ".pem", ".key", ".p12", ".pfx")
_BASE_SKIP_DIRS = frozenset({".git", ".obsidian", ".raw", ".archive", ".sub", "node_modules", "__pycache__", "past"})


def get_skip_dirs() -> set[str]:
    extra = os.environ.get("STRATUM_IGNORE_DIRS", "")
    custom = {s.strip() for s in extra.split(",") if s.strip()}
    return set(_BASE_SKIP_DIRS) | custom


SKIP_DIRS = get_skip_dirs()
DEFAULT_SAFE_INBOX_EXTS: frozenset[str] = frozenset({
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".hwpx",
    ".hwp",
    ".docx",
    ".pptx",
    ".xlsx",
    ".csv",
    ".txt",
    ".md",
})


def _load_plugin_inbox_config(plugin_id: str) -> dict[str, Any] | None:
    pid = (plugin_id or "").strip().lower()
    if not re.match(r"^[a-z0-9][a-z0-9-]{1,48}$", pid):
        return None
    bundled = Path(os.environ.get("STRATUM_PLUGINS_DIR", str(Path(__file__).resolve().parents[1] / "plugins"))).resolve()
    user_dir = Path(os.environ.get("STRATUM_USER_PLUGINS_DIR", str(get_app_data_dir() / "plugins"))).resolve()
    for base in (user_dir, bundled):
        manifest_fp = base / pid / "manifest.json"
        if not manifest_fp.is_file():
            continue
        try:
            raw = json.loads(manifest_fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        cfg = raw.get("inbox_config") if isinstance(raw, dict) else None
        if isinstance(cfg, dict):
            return cfg
    return None


def _is_windows() -> bool:
    return os.name == "nt"


def _load_dotenv(env_path: Path) -> None:
    """Lightweight stdlib .env loader (existing OS env vars always win)."""
    if os.environ.get("STRATUM_DISABLE_DOTENV", "").strip() == "1":
        return
    if not env_path.is_file():
        return
    try:
        text = env_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        else:
            for idx, ch in enumerate(val):
                if ch == "#" and idx > 0 and val[idx - 1].isspace():
                    val = val[:idx].rstrip()
                    break
        os.environ.setdefault(key, val)


_load_dotenv(Path(__file__).resolve().parents[1] / ".env")


def get_app_data_dir() -> Path:
    env_dir = os.environ.get("STRATUM_APP_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    if _is_windows():
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return (Path(base) / "stratum").resolve()


def get_vault_root() -> Path:
    raw = os.environ.get("STRATUM_VAULT") or os.environ.get("NOTES_DIR") or str(Path.home() / "stratum-vault")
    return Path(raw).resolve()


def get_vault_id(vault_root: Path | str | None = None) -> str:
    """Return a deterministic 12-char SHA-256 ID for a normalized vault path."""
    resolved = Path(vault_root if vault_root is not None else get_vault_root()).resolve()
    norm = str(resolved).replace("\\", "/")
    if _is_windows():
        norm = norm.lower()
    norm = norm.rstrip("/") or "/"
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


def get_vault_data_dir(vault_root: Path | str | None = None) -> Path:
    """Return the isolated per-vault storage directory under APP_DATA_DIR/vaults/<id>."""
    return (get_app_data_dir() / "vaults" / get_vault_id(vault_root)).resolve()


def get_proposals_dir() -> Path:
    raw = os.environ.get("STRATUM_PROPOSALS_DIR") or str(get_vault_data_dir() / "proposals")
    return Path(raw).resolve()


def get_inbox_index_file() -> Path:
    raw = os.environ.get("STRATUM_INBOX_INDEX_FILE") or str(get_vault_data_dir() / "inbox-index.json")
    return Path(raw).resolve()


def get_automation_config_file() -> Path:
    raw = os.environ.get("STRATUM_AUTOMATION_CONFIG_FILE") or str(get_vault_data_dir() / "automation-config.json")
    return Path(raw).resolve()


def get_automation_log_file() -> Path:
    raw = os.environ.get("STRATUM_AUTOMATION_LOG_FILE") or str(get_vault_data_dir() / "automation-log.jsonl")
    return Path(raw).resolve()


def get_inbox_dir() -> Path:
    raw = os.environ.get("STRATUM_INBOX_DIR") or str(get_vault_data_dir() / "inbox")
    return Path(raw).resolve()


def get_handoff_dir() -> Path:
    raw = os.environ.get("STRATUM_HANDOFF_DIR") or str(get_vault_data_dir() / "handoff")
    return Path(raw).resolve()


def get_proposals_backup_dir() -> Path:
    raw = os.environ.get("STRATUM_PROPOSALS_BACKUP_DIR") or str(get_vault_data_dir() / "audit" / "proposals")
    return Path(raw).resolve()


def _mirror_proposal_backup(fp: Path, raw_json: str) -> None:
    backup_dir = get_proposals_backup_dir()
    explicit_env = bool(os.environ.get("STRATUM_PROPOSALS_BACKUP_DIR", "").strip())
    try:
        if _is_windows() and not explicit_env:
            if not backup_dir.drive or not Path(backup_dir.drive + "\\").exists():
                return
        backup_dir.mkdir(parents=True, exist_ok=True)
        dest = (backup_dir / fp.name).resolve()
        tmp = dest.with_suffix(dest.suffix + ".tmp_stratum")
        tmp.write_text(raw_json, encoding="utf-8", newline="\n")
        os.replace(tmp, dest)
    except Exception:
        pass


HANDOFF_BOXES = ("from-gemini", "from-pickle", "done")
HANDOFF_ASSIGNEES = ("에이전트 B", "에이전트 A", "사용자")
HANDOFF_STATUSES = ("대기", "에이전트 B 진행 중", "에이전트 A 진행 중", "확인 필요", "완료")
HANDOFF_AREAS = ("일반", "문서·위키", "프로젝트", "자동화", "기타")
HANDOFF_PRIORITIES = ("높음", "보통", "낮음")


def get_runtime_file() -> Path:
    return get_app_data_dir() / "runtime.json"


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_file(fp: Path) -> str:
    digest = hashlib.sha256()
    with fp.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _is_sensitive_path(rel_or_name: str) -> bool:
    if not rel_or_name:
        return False
    for seg in rel_or_name.replace("\\", "/").split("/"):
        low = seg.strip().lower()
        if not low:
            continue
        if any(kw in low for kw in SENSITIVE_KEYWORDS):
            return True
        if low == ".env" or low.startswith(".env.") or any(low.endswith(ext) for ext in SENSITIVE_EXACT_OR_EXT):
            return True
    return False


def _is_sensitive_name(filename: str) -> bool:
    return _is_sensitive_path(filename)


def _plugin_subdir(plugin_id: str) -> str:
    cfg = _load_plugin_inbox_config(plugin_id)
    if cfg:
        raw_sub = str(cfg.get("subdir") or "").strip().lower()
        if re.match(r"^[a-z0-9][a-z0-9_-]{0,48}$", raw_sub):
            return raw_sub
    pid = (plugin_id or "").strip().lower()
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", pid).strip("-")
    return cleaned or "general"


def _plugin_allowed_exts(plugin_id: str) -> frozenset[str]:
    cfg = _load_plugin_inbox_config(plugin_id)
    if cfg and isinstance(cfg.get("allowed_extensions"), list):
        exts: set[str] = set()
        for item in cfg["allowed_extensions"]:
            cleaned = str(item or "").strip().lower()
            if not cleaned:
                continue
            if not cleaned.startswith("."):
                cleaned = "." + cleaned
            if re.match(r"^\.[a-z0-9]{1,16}$", cleaned):
                exts.add(cleaned)
        if exts:
            return frozenset(exts)
    return DEFAULT_SAFE_INBOX_EXTS


def _compute_unified_diff(
    old_content: str,
    new_content: str,
    from_label: str = "현재 버전",
    to_label: str = "제안 버전",
    max_lines: int = 2000,
) -> dict[str, Any]:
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
            diff_lines.append({
                "type": "ctx",
                "text": line[1:] if line.startswith(" ") else line,
                "old_line": old_ln,
                "new_line": new_ln,
            })
            old_ln += 1
            new_ln += 1

    return {
        "diff_lines": diff_lines[:max_lines],
        "truncated": len(diff_lines) > max_lines,
        "stats": {"added": added, "removed": removed},
    }


def _to_proposal_summary(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "path": record["path"],
        "reason": record.get("reason", ""),
        "source": record.get("source", "mcp"),
        "status": record["status"],
        "created_at": record["created_at"],
        "updated_at": record["updated_at"],
        "base_sha256": record.get("base_sha256", ""),
        "truncated": bool(record.get("truncated", False)),
        "stats": record.get("stats", {"added": 0, "removed": 0}),
        "resolution_note": record.get("resolution_note", ""),
        "require_review": bool(record.get("require_review", False)),
        "risk_level": str(record.get("risk_level", "")),
        "risk_reasons": list(record.get("risk_reasons") or []),
        "auto_approved": bool(record.get("auto_approved", False)),
        "decided_by": str(record.get("decided_by") or ("auto" if record.get("auto_approved") else ("user" if record.get("status") in ("accepted", "rejected") else ""))),
        "decided_at": str(record.get("decided_at") or ""),
        "user_modified": bool(record.get("user_modified", False)),
        "user_edit_stats": record.get("user_edit_stats") or {"added": 0, "removed": 0},
    }


def normalize_vault_rel_path(path_str: str, vault_root: Path | None = None) -> str:
    """Accept absolute path inside vault_root or vault-relative path; reject traversal, hidden, and sensitive paths."""
    root = (vault_root or get_vault_root()).resolve()
    raw = (path_str or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError("Invalid path")
    candidate = Path(raw)
    if candidate.is_absolute():
        resolved = candidate.resolve()
        try:
            rel_obj = resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"Path outside vault root rejected: {raw}") from exc
    else:
        cleaned = raw.replace("\\", "/").lstrip("/")
        if not cleaned:
            raise ValueError("Invalid path")
        effective_skip_dirs = SKIP_DIRS | get_skip_dirs()
        for seg in cleaned.split("/"):
            if not seg or seg in (".", ".."):
                continue
            if seg.startswith(".") or seg in effective_skip_dirs:
                raise PermissionError("Hidden or restricted path rejected")
        resolved = (root / cleaned).resolve()
        try:
            rel_obj = resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"Path traversal rejected: {raw}") from exc
    if not rel_obj.parts:
        raise ValueError("Invalid path")
    effective_skip_dirs = SKIP_DIRS | get_skip_dirs()
    for part in rel_obj.parts:
        if part.startswith(".") or part in effective_skip_dirs:
            raise PermissionError("Hidden or restricted path rejected")
    rel_posix = rel_obj.as_posix()
    if _is_sensitive_path(rel_posix):
        raise PermissionError("Sensitive file access blocked")
    return rel_posix


def _read_runtime() -> dict[str, Any] | None:
    rf = get_runtime_file()
    if not rf.is_file():
        return None
    try:
        data = json.loads(rf.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("base_url"):
            return data
    except Exception:
        return None
    return None


def request_stratum(
    method: str,
    endpoint: str,
    body: dict[str, Any] | None = None,
    timeout: float = 4.0,
) -> tuple[bool, Any]:
    """Call the running Stratum backend using runtime.json discovery."""
    rt = _read_runtime()
    if not rt:
        return False, {"offline": True, "error": "Stratum runtime.json not found"}

    base_url = str(rt["base_url"]).rstrip("/")
    token = str(rt.get("token") or "")
    url = f"{base_url}{endpoint}"
    headers = {}
    if token:
        headers["X-Stratum-Token"] = token
    data_bytes: bytes | None = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return True, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        err_text = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
            parsed = json.loads(err_body)
            err_text = str(parsed.get("error") or err_body)
        except Exception:
            err_text = str(exc)
        return False, {"offline": False, "status": exc.code, "error": err_text}
    except Exception as exc:
        return False, {"offline": True, "error": str(exc)}


def _scan_review_notes(vault_root: Path) -> list[dict[str, str]]:
    if not vault_root.is_dir():
        return []
    found: list[dict[str, str]] = []
    status_re = re.compile(r"(?m)^(?:status|review_status)\s*:\s*[\"']?\s*확인 필요\s*[\"']?\s*$")
    title_re = re.compile(r"(?m)^title\s*:\s*[\"']?(.*?)[\"']?\s*$")

    effective_skip = SKIP_DIRS | get_skip_dirs()
    for root, dirs, files in os.walk(vault_root):
        dirs[:] = [d for d in dirs if d not in effective_skip and not d.startswith(".")]
        for fname in sorted(files):
            if not fname.lower().endswith(".md") or _is_sensitive_name(fname):
                continue
            fp = Path(root) / fname
            try:
                with fp.open("r", encoding="utf-8", errors="replace") as f:
                    head = f.read(2048)
            except OSError:
                continue
            fm_match = re.match(r"^---\r?\n([\s\S]*?)\r?\n---", head)
            if not fm_match:
                continue
            fm_block = fm_match.group(1)
            if not status_re.search(fm_block):
                continue
            tm = title_re.search(fm_block)
            rel = fp.resolve().relative_to(vault_root).as_posix()
            found.append({
                "path": rel,
                "title": tm.group(1).strip() if tm and tm.group(1).strip() else fp.stem,
                "status": "확인 필요",
            })
    return found


def open_note(path: str, line: int = 0, split: str = "") -> dict[str, Any]:
    vault_root = get_vault_root()
    rel = normalize_vault_rel_path(path, vault_root)
    payload: dict[str, Any] = {"path": rel}
    if line and int(line) > 0:
        payload["line"] = int(line)
    if split in ("row", "column"):
        payload["split"] = split

    ok, res = request_stratum("POST", "/api/ui/open-note", payload)
    if ok:
        return {"ok": True, "mode": "live", "opened_in_app": True, "path": rel, "line": int(line or 0)}
    if not res.get("offline"):
        return {"ok": False, "mode": "live", "opened_in_app": False, "path": rel, "error": res.get("error", "")}

    abs_fp = (vault_root / rel).resolve()
    if not abs_fp.is_file():
        return {"ok": False, "mode": "offline", "opened_in_app": False, "path": rel, "error": f"Not found: {rel}"}
    return {
        "ok": True,
        "mode": "offline",
        "opened_in_app": False,
        "path": rel,
        "line": int(line or 0),
        "message": "Stratum 앱이 실행 중이 아니어서 창을 열지 못했습니다. 앱 실행 후 다시 호출하세요.",
    }


def propose_edit(
    path: str,
    content: str,
    reason: str = "",
    source: str = "mcp",
    require_review: bool = False,
) -> dict[str, Any]:
    vault_root = get_vault_root()
    rel = normalize_vault_rel_path(path, vault_root)
    abs_fp = (vault_root / rel).resolve()
    if abs_fp.suffix.lower() != ".md":
        raise ValueError("Only markdown files are supported for edit proposals")
    if _is_sensitive_name(abs_fp.name):
        raise PermissionError("Sensitive file proposal blocked")

    ok, res = request_stratum(
        "POST",
        "/api/proposals",
        {
            "path": rel,
            "content": content,
            "reason": reason,
            "source": source,
            "require_review": bool(require_review),
        },
    )
    if ok:
        return {
            "ok": True,
            "mode": "live",
            "auto_approved": bool(res.get("auto_approved", False)),
            "proposal": res.get("proposal", res),
        }
    if not res.get("offline"):
        return {"ok": False, "mode": "live", "error": res.get("error", ""), "status": res.get("status")}

    # Offline fallback: write 100% ProposalStore-compatible JSON directly
    if abs_fp.is_file():
        base_content = abs_fp.read_text(encoding="utf-8", errors="replace")
        base_sha = _sha256_text(base_content)
    else:
        base_content = ""
        base_sha = ""

    diff = _compute_unified_diff(base_content, content, from_label="현재 버전", to_label="제안 버전")
    now = _now_iso()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    proposal_id = f"prop_{stamp}_{uuid.uuid4().hex[:8]}"

    record: dict[str, Any] = {
        "id": proposal_id,
        "path": rel,
        "reason": (reason or "").strip(),
        "source": (source or "mcp").strip() or "mcp",
        "status": "pending",
        "created_at": now,
        "updated_at": now,
        "base_sha256": base_sha,
        "base_content": base_content,
        "proposed_content": content,
        "diff_lines": diff["diff_lines"],
        "truncated": diff["truncated"],
        "stats": diff["stats"],
        "resolution_note": "",
        "require_review": bool(require_review),
        "risk_level": "",
        "risk_reasons": [],
        "risk_evaluated": False,
        "auto_approved": False,
        "decided_by": "",
        "decided_at": "",
        "final_content": "",
        "user_modified": False,
        "user_edit_diff_lines": [],
        "user_edit_stats": {"added": 0, "removed": 0},
    }
    proposals_dir = get_proposals_dir()
    proposals_dir.mkdir(parents=True, exist_ok=True)
    fp = proposals_dir / f"{proposal_id}.json"
    raw_json = json.dumps(record, ensure_ascii=False, indent=2)
    tmp = fp.with_suffix(fp.suffix + ".tmp_stratum")
    tmp.write_text(raw_json, encoding="utf-8", newline="\n")
    os.replace(tmp, fp)
    _mirror_proposal_backup(fp, raw_json)

    return {
        "ok": True,
        "mode": "offline",
        "proposal": _to_proposal_summary(record),
        "message": "Stratum 앱이 꺼져 있어 로컬 검수 큐에 저장했습니다. 앱을 열면 알림 링에 표시됩니다.",
    }


def list_pending_reviews() -> dict[str, Any]:
    vault_root = get_vault_root()
    live_mode = False

    ok_p, res_p = request_stratum("GET", "/api/proposals?status=pending")
    if ok_p:
        live_mode = True
        pending_proposals = list(res_p.get("proposals") or [])
    else:
        pending_proposals = []
        p_dir = get_proposals_dir()
        if p_dir.is_dir():
            for fp in p_dir.glob("*.json"):
                try:
                    rec = json.loads(fp.read_text(encoding="utf-8"))
                    if rec.get("status") == "pending":
                        pending_proposals.append(_to_proposal_summary(rec))
                except Exception:
                    continue
            pending_proposals.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)

    ok_i, res_i = request_stratum("GET", "/api/inbox/items?status=queued")
    if ok_i:
        live_mode = True
        queued_inbox = list(res_i.get("items") or [])
    else:
        queued_inbox = []
        idx_file = get_inbox_index_file()
        if idx_file.is_file():
            try:
                idx_data = json.loads(idx_file.read_text(encoding="utf-8"))
                for item in (idx_data.get("items") or []):
                    if str(item.get("status", "")).lower() == "queued":
                        queued_inbox.append(item)
                queued_inbox.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
            except Exception:
                pass

    review_notes = _scan_review_notes(vault_root)

    ok_h, res_h = request_stratum("GET", "/api/handoff/cards?status=" + urllib.parse.quote("확인 필요"))
    if ok_h:
        live_mode = True
        review_handoffs = list(res_h.get("cards") or [])
    else:
        review_handoffs = [c for c in _scan_offline_handoff_cards() if c.get("status") == "확인 필요"]

    return {
        "ok": True,
        "mode": "live" if live_mode else "offline",
        "pending_proposals": pending_proposals,
        "queued_inbox": queued_inbox,
        "review_notes": review_notes,
        "review_handoffs": review_handoffs,
        "counts": {
            "pending_proposals": len(pending_proposals),
            "queued_inbox": len(queued_inbox),
            "review_notes": len(review_notes),
            "review_handoffs": len(review_handoffs),
        },
    }


def inbox_submit(file_path: str, plugin_id: str = "general", copy_to_inbox: bool = True) -> dict[str, Any]:
    _ = copy_to_inbox  # Only files already inside INBOX_DIR are accepted.
    raw_path = (file_path or "").strip()
    if not raw_path or "\x00" in raw_path:
        raise ValueError("Invalid file_path")
    inbox_root = get_inbox_dir().resolve()
    src = Path(raw_path).expanduser().resolve()
    try:
        rel_obj = src.relative_to(inbox_root)
    except ValueError as exc:
        raise PermissionError("Only files inside INBOX_DIR may be submitted") from exc
    if not rel_obj.parts or any(p.startswith(".") for p in rel_obj.parts):
        raise PermissionError("Hidden or invalid inbox path rejected")
    if _is_sensitive_path(rel_obj.as_posix()):
        raise PermissionError("Sensitive file submission blocked")
    allowed_exts = _plugin_allowed_exts(plugin_id)
    if src.suffix.lower() not in allowed_exts:
        raise ValueError(f"Unsupported file extension for {plugin_id}: {src.suffix}")
    if not src.exists():
        raise FileNotFoundError(f"File not found: {rel_obj.as_posix()}")
    if not src.is_file():
        raise ValueError(f"Not a file: {rel_obj.as_posix()}")

    ok, res = request_stratum(
        "POST",
        "/api/inbox/submit",
        {"file_path": str(src), "plugin_id": plugin_id, "copy_to_inbox": False},
    )
    if ok:
        return {"mode": "live", **res}
    if not res.get("offline"):
        return {"ok": False, "mode": "live", "error": res.get("error", ""), "status": res.get("status")}

    # Offline fallback: write 100% InboxService-compatible JSON directly
    sha256 = _sha256_file(src)
    idx_file = get_inbox_index_file()
    idx_data: dict[str, Any] = {"items": []}
    if idx_file.is_file():
        try:
            parsed = json.loads(idx_file.read_text(encoding="utf-8"))
            if isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
                idx_data = {"items": parsed["items"]}
        except Exception:
            pass

    for existing in idx_data["items"]:
        if existing.get("sha256") == sha256:
            return {
                "ok": True,
                "mode": "offline",
                "duplicate": True,
                "sha256": sha256,
                "item": existing,
                "message": f"Duplicate file already queued ({existing.get('filename', src.name)}).",
            }

    subdir = _plugin_subdir(plugin_id)
    inbox_path = str(src)

    now = _now_iso()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    item: dict[str, Any] = {
        "id": f"inb_{stamp}_{uuid.uuid4().hex[:8]}",
        "sha256": sha256,
        "plugin_id": (plugin_id or "general").strip() or "general",
        "subdir": subdir,
        "filename": Path(inbox_path).name,
        "original_path": inbox_path,
        "inbox_path": inbox_path,
        "size": src.stat().st_size,
        "status": "queued",
        "created_at": now,
        "updated_at": now,
        "output_note_path": "",
        "compressed_pdf_path": "",
    }
    idx_data["items"].append(item)
    idx_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = idx_file.with_suffix(idx_file.suffix + ".tmp_stratum")
    tmp.write_text(json.dumps(idx_data, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    os.replace(tmp, idx_file)

    return {
        "ok": True,
        "mode": "offline",
        "duplicate": False,
        "sha256": sha256,
        "item": item,
    }


def _pick_valid(val: Any, allowed: tuple[str, ...], default: str) -> str:
    s = str(val or "").strip()
    return s if s in allowed else default


def _normalize_area(val: Any, default: str = "문서·위키") -> str:
    s = str(val or "").strip()
    return s[:40] if s else default


def _yaml_scalar(val: str) -> str:
    return json.dumps(str(val or ""), ensure_ascii=False)


def _serialize_handoff_md(card: dict[str, Any], body: str = "") -> str:
    lines = [
        "---",
        f"id: {_yaml_scalar(card['id'])}",
        f"작업: {_yaml_scalar(card['title'])}",
        f"담당: {_yaml_scalar(card['assignee'])}",
        f"상태: {_yaml_scalar(card['status'])}",
        f"영역: {_yaml_scalar(card['area'])}",
        f"우선순위: {_yaml_scalar(card['priority'])}",
        f"요약: {_yaml_scalar(card.get('summary', ''))}",
        f"관련 링크: {_yaml_scalar(card.get('link', ''))}",
        f"마감일: {_yaml_scalar(card.get('due_date', ''))}",
        f"box: {_yaml_scalar(card['box'])}",
        f"created_at: {_yaml_scalar(card['created_at'])}",
        f"updated_at: {_yaml_scalar(card['updated_at'])}",
        "---",
    ]
    clean_body = (body or "").strip()
    if clean_body:
        return "\n".join(lines) + "\n\n" + clean_body + "\n"
    return "\n".join(lines) + "\n"


def _unquote_yaml(raw_val: str) -> str:
    v = raw_val.strip()
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        try:
            return str(json.loads(v))
        except Exception:
            return v[1:-1]
    if len(v) >= 2 and v[0] == "'" and v[-1] == "'":
        return v[1:-1].replace("''", "'")
    return v


def _parse_handoff_md(fp: Path, box: str) -> dict[str, Any]:
    raw = fp.read_text(encoding="utf-8", errors="replace")
    fm: dict[str, str] = {}
    body = raw.strip()
    m = re.match(r"^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)", raw)
    if m:
        body = raw[m.end():].strip()
        for line in m.group(1).splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            fm[k.strip()] = _unquote_yaml(v)

    def _g(ko_key: str, en_key: str, default: str = "") -> str:
        val = fm.get(ko_key)
        if not val:
            val = fm.get(en_key, "")
        return val if val else default

    return {
        "id": fm.get("id") or fp.stem,
        "title": _g("작업", "title", fp.stem),
        "assignee": _pick_valid(_g("담당", "assignee", "에이전트 B"), HANDOFF_ASSIGNEES, "에이전트 B"),
        "status": _pick_valid(_g("상태", "status", "대기"), HANDOFF_STATUSES, "대기"),
        "area": _normalize_area(_g("영역", "area", "문서·위키"), "문서·위키"),
        "priority": _pick_valid(_g("우선순위", "priority", "보통"), HANDOFF_PRIORITIES, "보통"),
        "summary": _g("요약", "summary", ""),
        "link": _g("관련 링크", "link", ""),
        "due_date": _g("마감일", "due_date", ""),
        "box": box,
        "body": body,
        "filename": fp.name,
        "file_path": str(fp.resolve()),
        "created_at": fm.get("created_at") or _now_iso(),
        "updated_at": fm.get("updated_at") or _now_iso(),
    }


def _scan_offline_handoff_cards() -> list[dict[str, Any]]:
    base = get_handoff_dir()
    if not base.is_dir():
        return []
    cards: list[dict[str, Any]] = []
    for box in HANDOFF_BOXES:
        box_dir = base / box
        if not box_dir.is_dir():
            continue
        for fp in box_dir.glob("*.md"):
            if fp.name.startswith((".", "_")):
                continue
            try:
                cards.append(_parse_handoff_md(fp, box))
            except Exception:
                continue
    cards.sort(key=lambda c: str(c.get("updated_at") or ""), reverse=True)
    return cards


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
    box: str = "from-gemini",
    source: str = "gemini",
) -> dict[str, Any]:
    payload = {
        "title": title,
        "assignee": assignee,
        "status": status,
        "area": area,
        "priority": priority,
        "summary": summary,
        "link": link,
        "due_date": due_date,
        "body": body,
        "box": box,
        "source": (source or "gemini").strip() or "gemini",
    }
    ok, res = request_stratum("POST", "/api/handoff/cards", payload)
    if ok:
        return {"ok": True, "mode": "live", "card": res.get("card", res)}
    if not res.get("offline"):
        return {"ok": False, "mode": "live", "error": res.get("error", ""), "status": res.get("status")}

    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("title is required")
    norm_status = _pick_valid(status, HANDOFF_STATUSES, "대기")
    target_box = "done" if norm_status == "완료" else (box if box in ("from-gemini", "from-pickle") else "from-gemini")
    base = get_handoff_dir()
    (base / target_box).mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    card_id = f"ho_{stamp}_{uuid.uuid4().hex[:6]}"
    now = _now_iso()
    card: dict[str, Any] = {
        "id": card_id,
        "title": clean_title,
        "assignee": _pick_valid(assignee, HANDOFF_ASSIGNEES, "에이전트 B"),
        "status": norm_status,
        "area": _normalize_area(area, "문서·위키"),
        "priority": _pick_valid(priority, HANDOFF_PRIORITIES, "보통"),
        "summary": (summary or "").strip(),
        "link": (link or "").strip(),
        "due_date": (due_date or "").strip(),
        "box": target_box,
        "created_at": now,
        "updated_at": now,
    }
    slug = re.sub(r'[\\/*?:"<>|\s]+', "_", clean_title).strip("_")[:40] or "card"
    dest = base / target_box / f"{card_id}_{slug}.md"
    tmp = dest.with_suffix(".md.tmp_stratum")
    tmp.write_text(_serialize_handoff_md(card, body), encoding="utf-8", newline="\n")
    os.replace(tmp, dest)
    return {"ok": True, "mode": "offline", "card": _parse_handoff_md(dest, target_box)}


def handoff_update(
    card_id: str,
    status: str = "",
    assignee: str = "",
    priority: str = "",
    area: str = "",
    title: str = "",
    summary: str = "",
    link: str = "",
    due_date: str = "",
    body: str = "",
    append_note: str = "",
) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    if status:
        updates["status"] = status
    if assignee:
        updates["assignee"] = assignee
    if priority:
        updates["priority"] = priority
    if area:
        updates["area"] = area
    if title:
        updates["title"] = title
    if summary:
        updates["summary"] = summary
    if link:
        updates["link"] = link
    if due_date:
        updates["due_date"] = due_date
    if body:
        updates["body"] = body
    if append_note:
        updates["append_note"] = append_note

    ok, res = request_stratum("PATCH", f"/api/handoff/cards/{urllib.parse.quote(card_id)}", updates)
    if ok:
        return {"ok": True, "mode": "live", "card": res.get("card", res)}
    if not res.get("offline"):
        return {"ok": False, "mode": "live", "error": res.get("error", ""), "status": res.get("status")}

    base = get_handoff_dir()
    found_fp: Path | None = None
    found_box = ""
    existing: dict[str, Any] | None = None
    for box in HANDOFF_BOXES:
        box_dir = base / box
        if not box_dir.is_dir():
            continue
        for fp in box_dir.glob("*.md"):
            try:
                parsed = _parse_handoff_md(fp, box)
                if parsed["id"] == card_id:
                    found_fp, found_box, existing = fp, box, parsed
                    break
            except Exception:
                continue
        if found_fp is not None:
            break
    if found_fp is None or existing is None:
        raise FileNotFoundError(f"Handoff card not found: {card_id}")

    next_status = _pick_valid(status or existing["status"], HANDOFF_STATUSES, existing["status"])
    next_body = body if body else existing["body"]
    if append_note.strip():
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        line = f"- **{stamp}**: {append_note.strip()}"
        next_body = f"{next_body.rstrip()}\n{line}" if next_body.strip() else line

    target_box = "done" if next_status == "완료" else ("from-gemini" if found_box == "done" else found_box)
    (base / target_box).mkdir(parents=True, exist_ok=True)
    dest = base / target_box / found_fp.name
    updated_card = {
        **existing,
        "title": title.strip() if title else existing["title"],
        "assignee": _pick_valid(assignee or existing["assignee"], HANDOFF_ASSIGNEES, existing["assignee"]),
        "status": next_status,
        "area": _normalize_area(area, existing["area"]),
        "priority": _pick_valid(priority or existing["priority"], HANDOFF_PRIORITIES, existing["priority"]),
        "summary": summary.strip() if summary else existing["summary"],
        "link": link.strip() if link else existing["link"],
        "due_date": due_date.strip() if due_date else existing["due_date"],
        "box": target_box,
        "updated_at": _now_iso(),
    }
    tmp = dest.with_suffix(".md.tmp_stratum")
    tmp.write_text(_serialize_handoff_md(updated_card, next_body), encoding="utf-8", newline="\n")
    os.replace(tmp, dest)
    if found_fp.resolve() != dest.resolve() and found_fp.exists():
        found_fp.unlink()
    return {"ok": True, "mode": "offline", "card": _parse_handoff_md(dest, target_box)}


def handoff_list(status: str = "", assignee: str = "", area: str = "") -> dict[str, Any]:
    params = {}
    if (status or "").strip():
        params["status"] = status.strip()
    if (assignee or "").strip():
        params["assignee"] = assignee.strip()
    if (area or "").strip():
        params["area"] = area.strip()
    qs = f"?{urllib.parse.urlencode(params)}" if params else ""
    ok, res = request_stratum("GET", f"/api/handoff/cards{qs}")
    if ok:
        cards = list(res.get("cards") or [])
        return {
            "ok": True,
            "mode": "live",
            "cards": cards,
            "count": len(cards),
            "review_count": int(res.get("review_count") or 0),
        }
    if not res.get("offline"):
        return {"ok": False, "mode": "live", "error": res.get("error", ""), "status": res.get("status")}

    cards = _scan_offline_handoff_cards()
    filtered = [
        c
        for c in cards
        if (not params.get("status") or c.get("status") == params["status"])
        and (not params.get("assignee") or c.get("assignee") == params["assignee"])
        and (not params.get("area") or c.get("area") == params["area"])
    ]
    review_count = sum(1 for c in cards if c.get("status") == "확인 필요")
    return {
        "ok": True,
        "mode": "offline",
        "cards": filtered,
        "count": len(filtered),
        "review_count": review_count,
    }


def exam_analyze(
    item_id: str = "",
    file_path: str = "",
    dpi: int = 165,
    jpeg_quality: int = 75,
) -> dict[str, Any]:
    clean_id = (item_id or "").strip()
    clean_fp = (file_path or "").strip()
    if not clean_id and not clean_fp:
        raise ValueError("item_id or file_path is required")
    payload: dict[str, Any] = {
        "dpi": int(dpi or 165),
        "jpeg_quality": int(jpeg_quality or 75),
    }
    if clean_id:
        payload["item_id"] = clean_id
    if clean_fp:
        payload["file_path"] = clean_fp

    ok, res = request_stratum("POST", "/api/exam/analyze", payload, timeout=60.0)
    if ok:
        return {"mode": "live", **res}
    if not res.get("offline"):
        return {"ok": False, "mode": "live", "error": res.get("error", ""), "status": res.get("status")}

    if clean_fp:
        queued = inbox_submit(clean_fp, plugin_id="exam-analyzer")
        return {
            **queued,
            "mode": "offline",
            "queued_only": True,
            "message": "Stratum 앱이 꺼져 있어 inbox/exam/ 큐에만 등록했습니다. 앱 실행 후 분석할 수 있습니다.",
        }
    return {
        "ok": False,
        "mode": "offline",
        "queued_only": False,
        "message": "Stratum 앱이 실행 중이 아니어서 item_id 분석을 바로 실행할 수 없습니다.",
    }


def office_convert(
    item_id: str = "",
    file_path: str = "",
    category: str = "수행평가",
    render_pdf: bool = True,
) -> dict[str, Any]:
    clean_id = (item_id or "").strip()
    clean_fp = (file_path or "").strip()
    if not clean_id and not clean_fp:
        raise ValueError("item_id or file_path is required")
    payload: dict[str, Any] = {
        "category": (category or "수행평가").strip() or "수행평가",
        "render_pdf": bool(render_pdf),
    }
    if clean_id:
        payload["item_id"] = clean_id
    if clean_fp:
        payload["file_path"] = clean_fp

    ok, res = request_stratum("POST", "/api/office/convert", payload, timeout=60.0)
    if ok:
        return {"mode": "live", **res}
    if not res.get("offline"):
        return {"ok": False, "mode": "live", "error": res.get("error", ""), "status": res.get("status")}

    if clean_fp:
        queued = inbox_submit(clean_fp, plugin_id="office-converter")
        return {
            **queued,
            "mode": "offline",
            "queued_only": True,
            "message": "Stratum 앱이 꺼져 있어 inbox/office/ 큐에만 등록했습니다. 앱 실행 후 변환할 수 있습니다.",
        }
    return {
        "ok": False,
        "mode": "offline",
        "queued_only": False,
        "message": "Stratum 앱이 실행 중이 아니어서 item_id 변환을 바로 실행할 수 없습니다.",
    }


def search_notes(
    query: str,
    *,
    mode: str = "hybrid",
    category: str = "",
    top_k: int = 10,
    use_graph: bool = True,
    include_past: bool = False,
) -> dict[str, Any] | None:
    """Query the running Stratum backend /api/search for full 4-Signal RRF results.

    Returns None when Stratum is offline, belongs to a different vault, or returns an error,
    so callers can seamlessly fall back to the local SQLite derived index.
    """
    rt = _read_runtime()
    if not rt:
        return None
    rt_vault = str(rt.get("vault_root") or "").strip()
    if rt_vault:
        try:
            if Path(rt_vault).resolve() != get_vault_root():
                return None
        except Exception:
            return None

    safe_mode = "text" if str(mode or "hybrid").strip().lower() == "text" else "hybrid"
    safe_k = max(1, min(int(top_k or 10), 50))
    params = {
        "q": query,
        "mode": safe_mode,
        "category": category or "",
        "top_k": str(safe_k),
        "use_graph": "1" if use_graph else "0",
        "include_past": "1" if include_past else "0",
    }
    qs = urllib.parse.urlencode(params)
    ok, data = request_stratum("GET", f"/api/search?{qs}", timeout=5.0)
    if not ok or not isinstance(data, dict):
        return None

    raw_results = data.get("results")
    if not isinstance(raw_results, list):
        return None

    results: list[dict[str, Any]] = []
    for item in raw_results[:safe_k]:
        if not isinstance(item, dict):
            continue
        rel = str(item.get("path") or "").replace("\\", "/")
        if not rel or _is_sensitive_path(rel):
            continue
        raw_score = item.get("score")
        if raw_score is None:
            raw_score = item.get("rrf_score", 0.0)
        entry: dict[str, Any] = {
            "path": rel,
            "title": str(item.get("title") or Path(rel).stem),
            "category": str(item.get("category") or ""),
            "score": round(float(raw_score or 0.0), 4),
            "snippet": str(item.get("matched_chunk") or item.get("summary") or "")[:240],
            "matched_section": str(item.get("matched_section") or ""),
            "line": int(item.get("line") or 0),
            "similarity": round(float(item.get("similarity") or 0.0), 4),
            "rrf_score": round(float(item.get("rrf_score") or 0.0), 5),
            "graph_boosted": bool(item.get("graph_boosted", False)),
        }
        if item.get("related_notes"):
            entry["related_notes"] = item["related_notes"]
        results.append(entry)

    out: dict[str, Any] = {
        "ok": True,
        "mode": "live",
        "search_mode": str(data.get("mode") or safe_mode),
        "engine": str(data.get("engine") or "stratum-live"),
        "query": query,
        "count": len(results),
        "results": results,
        "bridge_paths": data.get("bridge_paths") if isinstance(data.get("bridge_paths"), list) else [],
    }
    if data.get("fallback_reason"):
        out["fallback_reason"] = str(data["fallback_reason"])
    return out


def vault_lint() -> dict[str, Any]:
    ok, res = request_stratum("GET", "/api/lint", timeout=20.0)
    if ok:
        return {"ok": True, "mode": "live", **res}
    if not res.get("offline"):
        return {"ok": False, "mode": "live", "error": res.get("error", ""), "status": res.get("status")}
    return {
        "ok": False,
        "mode": "offline",
        "message": "Stratum 앱이 실행 중이 아니어서 볼트 Lint를 실행할 수 없습니다.",
    }


def automation_status(limit: int = 20) -> dict[str, Any]:
    safe_limit = max(1, min(int(limit or 20), 200))
    ok, res = request_stratum("GET", f"/api/automation/status?limit={safe_limit}", timeout=10.0)
    if ok:
        return {"ok": True, "mode": "live", **res}
    if not res.get("offline"):
        return {"ok": False, "mode": "live", "error": res.get("error", ""), "status": res.get("status")}

    cfg_file = get_automation_config_file()
    log_file = get_automation_log_file()
    cfg: dict[str, Any] = {}
    if cfg_file.is_file():
        try:
            parsed = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                cfg = parsed
        except Exception:
            pass
    recent: list[dict[str, Any]] = []
    if log_file.is_file():
        try:
            lines = [ln.strip() for ln in log_file.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            for raw in reversed(lines[-safe_limit:]):
                try:
                    ev = json.loads(raw)
                    if isinstance(ev, dict):
                        recent.append(ev)
                except Exception:
                    continue
        except Exception:
            pass
    return {
        "ok": True,
        "mode": "offline",
        "worker_running": False,
        "config": cfg,
        "recent_events": recent,
        "message": "Stratum 앱이 꺼져 있어 로컬 자동화 설정/로그만 조회했습니다.",
    }


def automation_run_now(force_immediate: bool = True) -> dict[str, Any]:
    ok, res = request_stratum("POST", "/api/automation/run-now", {"force_immediate": bool(force_immediate)}, timeout=60.0)
    if ok:
        return {"ok": True, "mode": "live", **res}
    if not res.get("offline"):
        return {"ok": False, "mode": "live", "error": res.get("error", ""), "status": res.get("status")}
    return {
        "ok": False,
        "mode": "offline",
        "message": "Stratum 앱이 실행 중이 아니어서 자동화 사이클을 실행할 수 없습니다.",
    }


def record_direct_edit(
    path: str,
    base_content: str,
    final_content: str,
    reason: str = "",
    source: str = "upsert_wiki_note",
    mode: str = "updated",
) -> dict[str, Any]:
    """Record a direct vault write (e.g. upsert_wiki_note) into the Stratum Decision Audit Trail."""
    vault_root = get_vault_root()
    rel = normalize_vault_rel_path(path, vault_root)
    if _is_sensitive_name(Path(rel).name):
        return {"ok": False, "skipped": True, "error": "Sensitive file skipped"}

    diff = _compute_unified_diff(base_content, final_content, from_label="기존 버전", to_label="에이전트 반영본")
    now = _now_iso()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    proposal_id = f"dir_{stamp}_{uuid.uuid4().hex[:8]}"
    clean_reason = (reason or "").strip() or f"직접 반영 ({mode})"
    record: dict[str, Any] = {
        "id": proposal_id,
        "path": rel,
        "reason": clean_reason,
        "source": (source or "upsert_wiki_note").strip() or "upsert_wiki_note",
        "status": "accepted",
        "created_at": now,
        "updated_at": now,
        "decided_at": now,
        "decided_by": "auto",
        "auto_approved": True,
        "require_review": False,
        "risk_level": "low",
        "risk_reasons": [f"direct-write ({mode})"],
        "risk_evaluated": True,
        "base_sha256": _sha256_text(base_content) if base_content else "",
        "base_content": base_content,
        "proposed_content": final_content,
        "final_content": final_content,
        "user_modified": False,
        "diff_lines": diff["diff_lines"],
        "user_edit_diff_lines": [],
        "truncated": diff["truncated"],
        "stats": diff["stats"],
        "user_edit_stats": {"added": 0, "removed": 0},
        "resolution_note": f"direct-write via {source} ({mode})",
    }
    proposals_dir = get_proposals_dir()
    proposals_dir.mkdir(parents=True, exist_ok=True)
    fp = proposals_dir / f"{proposal_id}.json"
    raw_json = json.dumps(record, ensure_ascii=False, indent=2)
    tmp = fp.with_suffix(fp.suffix + ".tmp_stratum")
    tmp.write_text(raw_json, encoding="utf-8", newline="\n")
    os.replace(tmp, fp)
    _mirror_proposal_backup(fp, raw_json)
    return {"ok": True, "proposal": _to_proposal_summary(record)}


def _offline_resolve_period(period: str, start_date: str, end_date: str) -> tuple[str, str, str]:
    import calendar
    from datetime import date, timedelta

    ref = date.today()
    s_in = (start_date or "").strip()
    e_in = (end_date or "").strip()
    if (s_in and re.match(r"^\d{4}-\d{2}-\d{2}$", s_in)) or (e_in and re.match(r"^\d{4}-\d{2}-\d{2}$", e_in)):
        so = s_in if re.match(r"^\d{4}-\d{2}-\d{2}$", s_in) else "1970-01-01"
        eo = e_in if re.match(r"^\d{4}-\d{2}-\d{2}$", e_in) else ref.isoformat()
        if so > eo:
            so, eo = eo, so
        return so, eo, f"{so}~{eo}"

    raw_p = (period or "quarter").strip()
    low = raw_p.lower()
    if low == "all":
        return "", "", "전체 기간"
    if low == "30d":
        return (ref - timedelta(days=29)).isoformat(), ref.isoformat(), "최근 30일"
    if low == "90d":
        return (ref - timedelta(days=89)).isoformat(), ref.isoformat(), "최근 90일"
    if low == "quarter":
        q = ((ref.month - 1) // 3) + 1
        sm = (q - 1) * 3 + 1
        em = sm + 2
        return date(ref.year, sm, 1).isoformat(), date(ref.year, em, calendar.monthrange(ref.year, em)[1]).isoformat(), f"{ref.year}-Q{q}"
    if low == "year":
        return f"{ref.year}-01-01", f"{ref.year}-12-31", f"{ref.year}"
    qm = re.match(r"^(\d{4})-Q([1-4])$", raw_p, re.IGNORECASE)
    if qm:
        yr, q = int(qm.group(1)), int(qm.group(2))
        sm = (q - 1) * 3 + 1
        em = sm + 2
        return date(yr, sm, 1).isoformat(), date(yr, em, calendar.monthrange(yr, em)[1]).isoformat(), f"{yr}-Q{q}"
    ym = re.match(r"^(\d{4})$", raw_p)
    if ym:
        yr = int(ym.group(1))
        return f"{yr}-01-01", f"{yr}-12-31", f"{yr}"
    return "", "", "전체 기간"


def _offline_build_chronicle(
    period: str = "quarter",
    start_date: str = "",
    end_date: str = "",
    category: str = "",
    include_lint: bool = False,
    limit: int = 120,
) -> dict[str, Any]:
    vault_root = get_vault_root()
    start_iso, end_iso, label = _offline_resolve_period(period, start_date, end_date)
    cat_filter = "" if (category or "").strip() in ("", "전체", "all") else category.strip()

    def _in_range(d_str: str) -> bool:
        if not d_str or len(d_str) < 10:
            return False
        day = d_str[:10]
        if start_iso and day < start_iso:
            return False
        if end_iso and day > end_iso:
            return False
        return True

    cl_hdr = re.compile(r"^##\s*(?:📝\s*)?변경\s*이력\b", re.IGNORECASE)
    cl_bold = re.compile(r"^\s*[-*]\s*\*\*(\d{4}-\d{2}-\d{2})(?:[^*]*)\*\*\s*[:：\-—]?\s*(.+)$")
    cl_plain = re.compile(r"^\s*[-*]\s*(\d{4}-\d{2}-\d{2})(?:\s+\d{2}:\d{2})?\s*[:：\-—]\s*(.+)$")
    log_hdr = re.compile(r"^##\s*\[(\d{4}-\d{2}-\d{2})(?:\s+\d{2}:\d{2})?\]\s*([^|\r\n]+?)\s*\|\s*(.+)$")
    log_det = re.compile(r"^\s*[-*]\s*\*\*상세\*\*\s*[:：]\s*(.+)$")

    events: list[dict[str, Any]] = []
    evolved: dict[str, dict[str, Any]] = {}
    lint_skipped = 0

    if vault_root.is_dir():
        effective_skip = SKIP_DIRS | get_skip_dirs()
        for root, dirs, files in os.walk(vault_root):
            dirs[:] = [d for d in dirs if d not in effective_skip and not d.startswith(".")]
            for fn in sorted(files):
                if not fn.lower().endswith(".md") or _is_sensitive_name(fn):
                    continue
                fp = Path(root) / fn
                rel = fp.resolve().relative_to(vault_root).as_posix()
                note_cat = rel.split("/", 1)[0] if "/" in rel else "기타"
                if cat_filter and note_cat != cat_filter:
                    continue
                try:
                    raw = fp.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                in_sec = False
                for line in raw.splitlines():
                    s = line.strip()
                    if not in_sec:
                        if cl_hdr.match(s):
                            in_sec = True
                        continue
                    if s.startswith("## ") or s == "---":
                        break
                    m = cl_bold.match(line) or cl_plain.match(line)
                    if not m:
                        continue
                    d_str, det = m.group(1).strip(), m.group(2).strip()
                    if not det or not _in_range(d_str):
                        continue
                    events.append({
                        "date": d_str,
                        "source": "changelog",
                        "path": rel,
                        "title": fp.stem,
                        "category": note_cat,
                        "label": "변경 이력",
                        "summary": det,
                        "is_decision": True,
                    })
                    cur = evolved.setdefault(rel, {
                        "path": rel,
                        "title": fp.stem,
                        "category": note_cat,
                        "revision_count": 0,
                        "latest_date": d_str,
                        "latest_reason": det,
                    })
                    cur["revision_count"] += 1
                    if d_str >= cur["latest_date"]:
                        cur["latest_date"] = d_str
                        cur["latest_reason"] = det

        log_fp = vault_root / "_LOG.md"
        if log_fp.is_file():
            try:
                log_lines = log_fp.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                log_lines = []
            cur_log: dict[str, Any] | None = None

            def _flush() -> None:
                nonlocal lint_skipped
                if cur_log is None:
                    return
                if not include_lint and cur_log["log_kind"].lower() == "lint":
                    lint_skipped += 1
                    return
                if not _in_range(cur_log["date"]):
                    return
                if cat_filter and cur_log["category"] != cat_filter:
                    return
                events.append(cur_log)

            for ln in log_lines:
                hm = log_hdr.match(ln.strip())
                if hm:
                    _flush()
                    kind = hm.group(3).strip()
                    title = hm.group(4).strip()
                    cur_log = {
                        "date": hm.group(1).strip(),
                        "source": "wiki_log",
                        "log_kind": kind,
                        "path": "_LOG.md",
                        "title": title,
                        "category": "프로젝트" if kind.lower() in ("upgrade", "decision", "feature") else "기타",
                        "label": title,
                        "summary": title,
                        "is_decision": kind.lower() not in ("lint", "sync"),
                    }
                    continue
                if cur_log is not None:
                    dm = log_det.match(ln)
                    if dm:
                        cur_log["summary"] = dm.group(1).strip()
            _flush()

        past_dir = vault_root / "past"
        if past_dir.is_dir():
            for fp in sorted(past_dir.glob("*.md"), key=lambda p: p.name.lower()):
                if _is_sensitive_name(fp.name):
                    continue
                pm = re.match(r"^(\d{4}-\d{2}-\d{2})_", fp.name)
                d_str = pm.group(1) if pm else datetime.fromtimestamp(fp.stat().st_mtime).strftime("%Y-%m-%d")
                if not _in_range(d_str):
                    continue
                if cat_filter and cat_filter != "기타":
                    continue
                events.append({
                    "date": d_str,
                    "source": "past",
                    "path": f"past/{fp.name}",
                    "title": re.sub(r"^\d{4}-\d{2}-\d{2}_(?:lint_)?", "", fp.stem),
                    "category": "기타",
                    "label": "과거 스냅샷",
                    "summary": "과거 개정판 스냅샷 보관",
                    "is_decision": False,
                })

        proposals_dir = get_proposals_dir()
        if proposals_dir.is_dir():
            for fp in sorted(proposals_dir.glob("*.json")):
                try:
                    rec = json.loads(fp.read_text(encoding="utf-8"))
                except Exception:
                    continue
                p_status = str(rec.get("status") or "")
                if p_status not in ("accepted", "rejected"):
                    continue
                rel = str(rec.get("path") or "").replace("\\", "/").lstrip("/")
                if not rel or _is_sensitive_name(Path(rel).name):
                    continue
                iso_raw = str(rec.get("decided_at") or rec.get("updated_at") or rec.get("created_at") or "")
                d_str = iso_raw[:10] if len(iso_raw) >= 10 else ""
                if not _in_range(d_str):
                    continue
                note_cat = rel.split("/", 1)[0] if "/" in rel else "기타"
                if cat_filter and note_cat != cat_filter:
                    continue
                ue_stats = rec.get("user_edit_stats") if isinstance(rec.get("user_edit_stats"), dict) else {}
                if p_status == "rejected":
                    verdict = "거절"
                elif rec.get("user_modified"):
                    verdict = f"수정 반영 (+{int(ue_stats.get('added') or 0)}/-{int(ue_stats.get('removed') or 0)})"
                elif rec.get("decided_by") == "auto" or rec.get("auto_approved"):
                    verdict = "자동 승인"
                else:
                    verdict = "직접 수락"
                parts = [f"판단: {verdict}"]
                if rec.get("reason"):
                    parts.append(f"제안: {str(rec['reason']).strip()}")
                if rec.get("resolution_note"):
                    parts.append(f"메모: {str(rec['resolution_note']).strip()}")
                events.append({
                    "date": d_str,
                    "source": "proposal_audit",
                    "path": rel,
                    "title": Path(rel).stem,
                    "category": note_cat,
                    "label": f"제안 판단 ({verdict})",
                    "summary": " · ".join(parts),
                    "is_decision": True,
                })

    events.sort(key=lambda e: e["date"], reverse=True)
    monthly: dict[str, dict[str, Any]] = {}
    cat_totals: dict[str, int] = {}
    src_counts: dict[str, int] = {"changelog": 0, "proposal_audit": 0, "wiki_log": 0, "past": 0}
    dec_count = 0
    for ev in events:
        src_counts[ev["source"]] = src_counts.get(ev["source"], 0) + 1
        if ev.get("is_decision"):
            dec_count += 1
        cat = ev.get("category") or "기타"
        cat_totals[cat] = cat_totals.get(cat, 0) + 1
        mk = ev["date"][:7]
        mb = monthly.setdefault(mk, {"month": mk, "total_events": 0, "by_category": {}, "top_tags": []})
        mb["total_events"] += 1
        mb["by_category"][cat] = mb["by_category"].get(cat, 0) + 1

    safe_limit = max(1, min(int(limit or 120), 1000))
    return {
        "ok": True,
        "mode": "offline",
        "summary": {
            "period": period or "quarter",
            "period_label": label,
            "start_date": start_iso,
            "end_date": end_iso,
            "total_events": len(events),
            "decision_count": dec_count,
            "changelog_count": src_counts.get("changelog", 0),
            "wiki_log_count": src_counts.get("wiki_log", 0),
            "past_snapshot_count": src_counts.get("past", 0),
            "proposal_audit_count": src_counts.get("proposal_audit", 0),
            "git_event_count": 0,
            "lint_skipped": lint_skipped,
            "active_notes_count": len(evolved),
            "category_totals": cat_totals,
            "top_tags": [],
        },
        "monthly_trends": [monthly[k] for k in sorted(monthly.keys())],
        "top_evolved_notes": sorted(evolved.values(), key=lambda x: (-x["revision_count"], x["latest_date"]))[:8],
        "events": events[:safe_limit],
    }


def vault_chronicle(
    period: str = "quarter",
    start_date: str = "",
    end_date: str = "",
    category: str = "",
    include_lint: bool = False,
    limit: int = 120,
) -> dict[str, Any]:
    params: dict[str, str] = {
        "period": (period or "quarter").strip(),
        "include_lint": "1" if include_lint else "0",
        "limit": str(max(1, min(int(limit or 120), 1000))),
    }
    if (start_date or "").strip():
        params["start_date"] = start_date.strip()
    if (end_date or "").strip():
        params["end_date"] = end_date.strip()
    if (category or "").strip():
        params["category"] = category.strip()
    ok, res = request_stratum("GET", f"/api/chronicle?{urllib.parse.urlencode(params)}", timeout=25.0)
    if ok:
        return {"ok": True, "mode": "live", **res}
    if not res.get("offline"):
        return {"ok": False, "mode": "live", "error": res.get("error", ""), "status": res.get("status")}
    return _offline_build_chronicle(period, start_date, end_date, category, include_lint, limit)


def generate_chronicle_report(
    period: str = "quarter",
    start_date: str = "",
    end_date: str = "",
    category: str = "",
    include_lint: bool = False,
    save_to_vault: bool = False,
    target_path: str = "",
) -> dict[str, Any]:
    payload = {
        "period": (period or "quarter").strip(),
        "start_date": (start_date or "").strip(),
        "end_date": (end_date or "").strip(),
        "category": (category or "").strip(),
        "include_lint": bool(include_lint),
        "save_to_vault": bool(save_to_vault),
        "target_path": (target_path or "").strip(),
    }
    ok, res = request_stratum("POST", "/api/chronicle/retrospective", payload, timeout=30.0)
    if ok:
        return {"ok": True, "mode": "live", **res}
    if not res.get("offline"):
        return {"ok": False, "mode": "live", "error": res.get("error", ""), "status": res.get("status")}

    data = _offline_build_chronicle(period, start_date, end_date, category, include_lint, limit=500)
    s = data["summary"]
    label = str(s["period_label"])
    date_range = f"{s['start_date']} ~ {s['end_date']}" if s["start_date"] or s["end_date"] else "전체 기록"
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    md_lines = [
        "---",
        f'title: "[연대기] {label} 의사결정·관심사 회고"',
        f'updated: "{now_str}"',
        'category: "인사이트"',
        'tags: ["연대기", "회고", "의사결정", "Chronicle"]',
        f'period: "{label}"',
        "---",
        "",
        f"# [연대기] {label} 의사결정·관심사 회고",
        "",
        "> [!ABSTRACT]",
        f"> **대상 기간**: {date_range} | 총 **{s['total_events']}건**(의사결정/변경 이력 **{s['decision_count']}건** · 진화 문서 **{s['active_notes_count']}건**).",
        "> 오프라인 모드로 생성된 회고 초안입니다 (`## 📝 변경 이력`, `_LOG.md`, `past/` 기준).",
        "",
        "## 주요 의사결정 연대기",
        "",
    ]
    for ev in data["events"][:60]:
        md_lines.append(f"- **{ev['date']}** `[{ev['label']}]` {ev.get('title') or ''} — {ev.get('summary') or ''}")
    md_lines.extend(["", "## 📝 변경 이력", f"- **{now_str[:10]}**: 오프라인 Chronicle 회고 생성 (`{label}`).", ""])
    markdown = "\n".join(md_lines)

    safe_label = re.sub(r'[\\/*?:"<>|]+', "_", label).strip("_")[:60] or "전체"
    default_rel = f"인사이트/[연대기] {safe_label} 의사결정·관심사 회고.md"
    rel = normalize_vault_rel_path(target_path or default_rel, get_vault_root())
    if not rel.lower().endswith(".md"):
        raise ValueError("target_path must end with .md")
    if _is_sensitive_name(Path(rel).name):
        raise PermissionError("Sensitive file path blocked")

    saved_path = ""
    proposed = False
    proposal_summary: dict[str, Any] | None = None
    if save_to_vault:
        # Governance: offline MCP fallback never overwrites vault directly; route through ProposalStore.
        prop_res = propose_edit(
            path=rel,
            content=markdown,
            reason=f"오프라인 Chronicle 회고 ({label})",
            source="mcp",
            require_review=False,
        )
        proposed = bool(prop_res.get("ok"))
        proposal_summary = prop_res.get("proposal")

    out: dict[str, Any] = {
        "ok": True,
        "mode": "offline",
        "period_label": label,
        "suggested_path": rel,
        "saved_path": saved_path,
        "saved": False,
        "proposed": proposed,
        "markdown": markdown,
        "summary": s,
    }
    if proposal_summary is not None:
        out["proposal"] = proposal_summary
    return out
