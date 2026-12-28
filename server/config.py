"""Configuration and safe path resolution for Stratum backend."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import shutil
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(os.environ.get("STRATUM_PROJECT_ROOT") or Path(__file__).resolve().parents[1]).resolve()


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


_load_dotenv(PROJECT_ROOT / ".env")

DEFAULT_VAULT_ROOT = str(Path.home() / "stratum-vault")
DEFAULT_LOG_DIR = str(Path.home() / ".stratum" / "rag")


def get_app_data_dir() -> Path:
    env_dir = os.environ.get("STRATUM_APP_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    if _is_windows():
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return (Path(base) / "stratum").resolve()


VAULT_ROOT = Path(os.environ.get("STRATUM_VAULT", DEFAULT_VAULT_ROOT)).resolve()
LOG_DIR = Path(os.environ.get("STRATUM_LOG_DIR", DEFAULT_LOG_DIR)).resolve()
ALLOW_INSECURE_NO_AUTH = os.environ.get("STRATUM_ALLOW_NO_AUTH", "").strip() == "1"
_raw_ui_token = os.environ.get("STRATUM_TOKEN", "").strip()
AUTH_TOKEN = _raw_ui_token if _raw_ui_token else ("" if ALLOW_INSECURE_NO_AUTH else secrets.token_hex(24))
_raw_agent_token = os.environ.get("STRATUM_AGENT_TOKEN", "").strip()
AGENT_TOKEN = _raw_agent_token if _raw_agent_token else ("" if ALLOW_INSECURE_NO_AUTH else secrets.token_hex(24))

ALLOWED_TICKET_SCOPES = frozenset({"events", "raw"})


def issue_scoped_ticket(scope: str, ttl_sec: int = 900) -> str:
    """Issue a short-lived HMAC-signed ticket scoped strictly to 'events' or 'raw'."""
    norm_scope = (scope or "").strip().lower()
    if norm_scope not in ALLOWED_TICKET_SCOPES:
        raise ValueError("Invalid ticket scope")
    if not AUTH_TOKEN:
        return ""
    exp = int(time.time()) + max(30, min(int(ttl_sec or 900), 3600))
    payload = f"{norm_scope}:{exp}".encode("utf-8")
    sig = hmac.new(AUTH_TOKEN.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return f"{norm_scope}.{exp}.{sig}"


def verify_scoped_ticket(ticket: str, expected_scope: str) -> bool:
    """Verify a short-lived scoped ticket in constant time."""
    if not AUTH_TOKEN or not ticket:
        return False
    norm_expected = (expected_scope or "").strip().lower()
    if norm_expected not in ALLOWED_TICKET_SCOPES:
        return False
    parts = ticket.split(".")
    if len(parts) != 3:
        return False
    scope, exp_raw, sig = parts
    if scope != norm_expected or not exp_raw.isdigit() or not sig:
        return False
    exp = int(exp_raw)
    if exp < int(time.time()):
        return False
    payload = f"{scope}:{exp}".encode("utf-8")
    expected_sig = hmac.new(AUTH_TOKEN.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected_sig)

APP_DATA_DIR = get_app_data_dir()
VAULT_DATA_DIR = APP_DATA_DIR
DEFAULT_INBOX_DIR = str(APP_DATA_DIR / "inbox")
DEFAULT_HANDOFF_DIR = str(APP_DATA_DIR / "handoff")
DEFAULT_PROPOSALS_BACKUP_DIR = str(APP_DATA_DIR / "audit" / "proposals")
RECOVERY_DIR = APP_DATA_DIR / "recovery"
PROPOSALS_DIR = APP_DATA_DIR / "proposals"
PROPOSALS_BACKUP_DIR = Path(DEFAULT_PROPOSALS_BACKUP_DIR)
PLUGIN_STATE_FILE = APP_DATA_DIR / "plugin-state.json"
PLUGINS_DIR = Path(
    os.environ.get("STRATUM_PLUGINS_DIR", str(PROJECT_ROOT / "plugins"))
).resolve()
USER_PLUGINS_DIR = APP_DATA_DIR / "plugins"
INBOX_DIR = Path(DEFAULT_INBOX_DIR)
INBOX_INDEX_FILE = APP_DATA_DIR / "inbox-index.json"
CHAT_DIR = APP_DATA_DIR / "chat"
CHAT_CONFIG_FILE = APP_DATA_DIR / "chat-config.json"
HANDOFF_DIR = Path(DEFAULT_HANDOFF_DIR)
AUTOMATION_CONFIG_FILE = APP_DATA_DIR / "automation-config.json"
AUTOMATION_LOG_FILE = APP_DATA_DIR / "automation-log.jsonl"
SEARCH_INDEX_FILE = APP_DATA_DIR / "cache" / "vault_index.sqlite"
SEARCH_CONFIG_FILE = APP_DATA_DIR / "search-config.json"

_LEGACY_DIRS = ("recovery", "proposals", "chat", "inbox", "handoff", "audit/proposals")
_LEGACY_FILES = ("cache/vault_index.sqlite", "inbox-index.json", "automation-config.json", "automation-log.jsonl")


def get_vault_id(vault_root: Path | str | None = None) -> str:
    """Return a deterministic 12-char SHA-256 ID for a normalized vault path."""
    resolved = Path(vault_root if vault_root is not None else VAULT_ROOT).resolve()
    norm = str(resolved).replace("\\", "/")
    if _is_windows():
        norm = norm.lower()
    norm = norm.rstrip("/") or "/"
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


def get_vault_data_dir(
    vault_root: Path | str | None = None,
    app_data_dir: Path | None = None,
) -> Path:
    """Return the isolated per-vault storage directory under APP_DATA_DIR/vaults/<id>."""
    base = (app_data_dir if app_data_dir is not None else APP_DATA_DIR).resolve()
    return (base / "vaults" / get_vault_id(vault_root)).resolve()


def migrate_legacy_global_state_if_needed(
    vault_root: Path | str | None = None,
    app_data_dir: Path | None = None,
) -> bool:
    """Copy legacy global APP_DATA_DIR state once into the first vault's isolated folder."""
    try:
        base = (app_data_dir if app_data_dir is not None else APP_DATA_DIR).resolve()
        resolved_vault = Path(vault_root if vault_root is not None else VAULT_ROOT).resolve()
        vdir = get_vault_data_dir(resolved_vault, base)
        global_marker = base / ".legacy-migrated"
        vault_marker = vdir / ".migrated"
        if global_marker.is_file() or vault_marker.is_file():
            return False

        existing_dirs = [rel for rel in _LEGACY_DIRS if (base / rel).is_dir()]
        existing_files = [rel for rel in _LEGACY_FILES if (base / rel).is_file()]
        if not existing_dirs and not existing_files:
            return False

        meta = json.dumps(
            {
                "vault_id": get_vault_id(resolved_vault),
                "vault_root": str(resolved_vault),
                "migrated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            },
            ensure_ascii=False,
            indent=2,
        )

        # If target vault already holds isolated data, mark it without overwriting.
        if any((vdir / rel).exists() for rel in (*_LEGACY_DIRS, *_LEGACY_FILES)):
            vdir.mkdir(parents=True, exist_ok=True)
            vault_marker.write_text(meta, encoding="utf-8", newline="\n")
            return False

        vdir.mkdir(parents=True, exist_ok=True)
        for rel in existing_dirs:
            shutil.copytree(base / rel, vdir / rel, dirs_exist_ok=True)
        for rel in existing_files:
            dst = vdir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(base / rel, dst)

        vault_marker.write_text(meta, encoding="utf-8", newline="\n")
        global_marker.write_text(meta, encoding="utf-8", newline="\n")
        return True
    except OSError:
        return False


def configure_vault_paths(
    vault_root: Path | str | None = None,
    app_data_dir: Path | None = None,
    *,
    migrate_legacy: bool = False,
) -> Path:
    """Recompute global and per-vault paths while letting explicit STRATUM_* env vars win."""
    global VAULT_ROOT, APP_DATA_DIR, VAULT_DATA_DIR
    global DEFAULT_INBOX_DIR, DEFAULT_HANDOFF_DIR, DEFAULT_PROPOSALS_BACKUP_DIR
    global RECOVERY_DIR, PROPOSALS_DIR, PROPOSALS_BACKUP_DIR
    global PLUGIN_STATE_FILE, PLUGINS_DIR, USER_PLUGINS_DIR
    global INBOX_DIR, INBOX_INDEX_FILE, CHAT_DIR, CHAT_CONFIG_FILE
    global HANDOFF_DIR, AUTOMATION_CONFIG_FILE, AUTOMATION_LOG_FILE
    global SEARCH_INDEX_FILE, SEARCH_CONFIG_FILE

    if vault_root is not None:
        VAULT_ROOT = Path(vault_root).resolve()
    else:
        VAULT_ROOT = Path(os.environ.get("STRATUM_VAULT", DEFAULT_VAULT_ROOT)).resolve()

    if app_data_dir is not None:
        APP_DATA_DIR = Path(app_data_dir).resolve()
    else:
        APP_DATA_DIR = get_app_data_dir()

    VAULT_DATA_DIR = get_vault_data_dir(VAULT_ROOT, APP_DATA_DIR)
    if migrate_legacy:
        migrate_legacy_global_state_if_needed(VAULT_ROOT, APP_DATA_DIR)

    # Global paths shared across vaults
    PLUGIN_STATE_FILE = Path(
        os.environ.get("STRATUM_PLUGIN_STATE_FILE", str(APP_DATA_DIR / "plugin-state.json"))
    ).resolve()
    PLUGINS_DIR = Path(
        os.environ.get("STRATUM_PLUGINS_DIR", str(PROJECT_ROOT / "plugins"))
    ).resolve()
    USER_PLUGINS_DIR = Path(
        os.environ.get("STRATUM_USER_PLUGINS_DIR", str(APP_DATA_DIR / "plugins"))
    ).resolve()
    CHAT_CONFIG_FILE = Path(
        os.environ.get("STRATUM_CHAT_CONFIG_FILE", str(APP_DATA_DIR / "chat-config.json"))
    ).resolve()
    SEARCH_CONFIG_FILE = Path(
        os.environ.get("STRATUM_SEARCH_CONFIG_FILE", str(APP_DATA_DIR / "search-config.json"))
    ).resolve()

    # Vault-isolated paths under APP_DATA_DIR/vaults/<vault-id>/
    DEFAULT_INBOX_DIR = str(VAULT_DATA_DIR / "inbox")
    DEFAULT_HANDOFF_DIR = str(VAULT_DATA_DIR / "handoff")
    DEFAULT_PROPOSALS_BACKUP_DIR = str(VAULT_DATA_DIR / "audit" / "proposals")

    RECOVERY_DIR = Path(
        os.environ.get("STRATUM_RECOVERY_DIR", str(VAULT_DATA_DIR / "recovery"))
    ).resolve()
    PROPOSALS_DIR = Path(
        os.environ.get("STRATUM_PROPOSALS_DIR", str(VAULT_DATA_DIR / "proposals"))
    ).resolve()
    PROPOSALS_BACKUP_DIR = Path(
        os.environ.get("STRATUM_PROPOSALS_BACKUP_DIR", DEFAULT_PROPOSALS_BACKUP_DIR)
    ).resolve()
    INBOX_DIR = Path(
        os.environ.get("STRATUM_INBOX_DIR", DEFAULT_INBOX_DIR)
    ).resolve()
    INBOX_INDEX_FILE = Path(
        os.environ.get("STRATUM_INBOX_INDEX_FILE", str(VAULT_DATA_DIR / "inbox-index.json"))
    ).resolve()
    CHAT_DIR = Path(
        os.environ.get("STRATUM_CHAT_DIR", str(VAULT_DATA_DIR / "chat"))
    ).resolve()
    HANDOFF_DIR = Path(
        os.environ.get("STRATUM_HANDOFF_DIR", DEFAULT_HANDOFF_DIR)
    ).resolve()
    AUTOMATION_CONFIG_FILE = Path(
        os.environ.get("STRATUM_AUTOMATION_CONFIG_FILE", str(VAULT_DATA_DIR / "automation-config.json"))
    ).resolve()
    AUTOMATION_LOG_FILE = Path(
        os.environ.get("STRATUM_AUTOMATION_LOG_FILE", str(VAULT_DATA_DIR / "automation-log.jsonl"))
    ).resolve()
    SEARCH_INDEX_FILE = Path(
        os.environ.get("STRATUM_SEARCH_INDEX_FILE", str(VAULT_DATA_DIR / "cache" / "vault_index.sqlite"))
    ).resolve()
    return VAULT_DATA_DIR


configure_vault_paths(migrate_legacy=False)

# Only allow writing/reading real queue.db embeddings when explicitly opted in via STRATUM_USE_RAG=1.
USE_REAL_RAG = os.environ.get("STRATUM_USE_RAG", "").strip() == "1"

_BASE_SKIP_DIRS = frozenset({
    ".git",
    ".obsidian",
    ".raw",
    ".archive",
    ".sub",
    "node_modules",
    "__pycache__",
})


def get_skip_dirs() -> set[str]:
    extra = os.environ.get("STRATUM_IGNORE_DIRS", "")
    custom = {s.strip() for s in extra.split(",") if s.strip()}
    return set(_BASE_SKIP_DIRS) | custom


SKIP_DIRS = get_skip_dirs()

_FALLBACK_CATEGORY_PALETTE = (
    "#e09145",
    "#f4c38d",
    "#d6d3d1",
    "#a8a29e",
    "#9c826b",
    "#8e9aaf",
    "#7fa99b",
)

CATEGORY_COLORS = {
    "기타": "#78716c",
    "General": "#78716c",
}


def get_vault_categories(vault_root: Path | None = None) -> tuple[str, ...]:
    """Return categories from STRATUM_CATEGORIES env override or top-level vault folders."""
    env_raw = os.environ.get("STRATUM_CATEGORIES", "").strip()
    if env_raw:
        return tuple(dict.fromkeys(c.strip() for c in env_raw.split(",") if c.strip()))
    root = (vault_root or VAULT_ROOT).resolve()
    if not root.is_dir():
        return ()
    ignored = SKIP_DIRS | get_skip_dirs() | {"past"}
    cats: list[str] = []
    try:
        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            name = entry.name
            if name in ignored or name.startswith((".", "_")):
                continue
            cats.append(name)
    except OSError:
        return ()
    return tuple(cats)


def get_category_color(category: str) -> str:
    """Return a deterministic Stratum palette color for any category name."""
    if category in CATEGORY_COLORS:
        return CATEGORY_COLORS[category]
    idx = sum(ord(ch) for ch in (category or "")) % len(_FALLBACK_CATEGORY_PALETTE)
    return _FALLBACK_CATEGORY_PALETTE[idx]


STANDARD_CATEGORIES = get_vault_categories()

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

SUPPORTED_EXTENSIONS = {
    ".md": "markdown",
    ".pdf": "pdf",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".gif": "image",
    ".svg": "image",
}


def is_sensitive_path(rel_or_name: str) -> bool:
    """Return True if any segment of a relative path or filename matches sensitive patterns."""
    if not rel_or_name:
        return False
    parts = rel_or_name.replace("\\", "/").split("/")
    for seg in parts:
        low = seg.strip().lower()
        if not low:
            continue
        if any(kw in low for kw in SENSITIVE_KEYWORDS):
            return True
        if low == ".env" or low.startswith(".env.") or any(low.endswith(ext) for ext in SENSITIVE_EXACT_OR_EXT):
            return True
    return False


def is_sensitive_name(filename: str) -> bool:
    return is_sensitive_path(filename)


def resolve_vault_path(
    rel_path: str,
    must_exist: bool = False,
    *,
    allow_hidden: bool = False,
    allow_sensitive: bool = False,
    allowed_extensions: set[str] | frozenset[str] | None = None,
) -> Path:
    """Resolve a vault-relative posix path strictly inside VAULT_ROOT with central security guards."""
    if rel_path is None:
        raise ValueError("Missing path")
    cleaned = rel_path.replace("\\", "/").lstrip("/").strip()
    if not cleaned or "\x00" in cleaned:
        raise ValueError("Invalid path")

    effective_skip_dirs = SKIP_DIRS | get_skip_dirs()
    # Pre-resolution segment checks (catch hidden/restricted segments even before symlink/resolve)
    if not allow_hidden:
        for seg in cleaned.split("/"):
            if not seg or seg == ".":
                continue
            if seg == "..":
                continue
            if seg.startswith(".") or seg in effective_skip_dirs:
                raise PermissionError("Hidden or restricted path rejected")

    vault_root = VAULT_ROOT.resolve()
    candidate = (vault_root / cleaned).resolve()
    try:
        rel_obj = candidate.relative_to(vault_root)
    except ValueError as exc:
        raise ValueError("Path traversal rejected") from exc

    if not rel_obj.parts:
        raise ValueError("Invalid path")

    if not allow_hidden:
        for part in rel_obj.parts:
            if part.startswith(".") or part in effective_skip_dirs:
                raise PermissionError("Hidden or restricted path rejected")

    if not allow_sensitive and is_sensitive_path(rel_obj.as_posix()):
        raise PermissionError("Sensitive file access blocked")

    if allowed_extensions is not None:
        norm_exts = {e.lower() for e in allowed_extensions}
        if candidate.suffix.lower() not in norm_exts:
            raise ValueError("Unsupported file extension")

    if must_exist and not candidate.exists():
        raise FileNotFoundError(f"Not found: {cleaned}")
    return candidate


def resolve_inbox_path(
    raw_path: str,
    *,
    must_exist: bool = True,
    allowed_extensions: set[str] | frozenset[str] | None = None,
) -> Path:
    """Resolve a path strictly inside INBOX_DIR, blocking symlinks outside INBOX_DIR and hidden/sensitive files."""
    cleaned = (raw_path or "").strip()
    if not cleaned or "\x00" in cleaned:
        raise ValueError("Invalid file_path")
    inbox_root = INBOX_DIR.resolve()
    candidate = Path(cleaned).expanduser().resolve()
    try:
        rel_obj = candidate.relative_to(inbox_root)
    except ValueError as exc:
        raise PermissionError("Only files inside INBOX_DIR may be submitted") from exc
    if not rel_obj.parts:
        raise ValueError("Invalid file_path")
    for part in rel_obj.parts:
        if part.startswith("."):
            raise PermissionError("Hidden path rejected")
    if is_sensitive_path(rel_obj.as_posix()):
        raise PermissionError("Sensitive file submission blocked")
    if allowed_extensions is not None:
        norm_exts = {e.lower() for e in allowed_extensions}
        if candidate.suffix.lower() not in norm_exts:
            raise ValueError("Unsupported file extension")
    if must_exist:
        if not candidate.exists():
            raise FileNotFoundError("File not found")
        if not candidate.is_file():
            raise ValueError("Not a file")
    return candidate


def to_rel_posix(abs_path: Path | str) -> str:
    """Convert an absolute path inside VAULT_ROOT to a posix relative string."""
    p = Path(abs_path).resolve()
    return p.relative_to(VAULT_ROOT.resolve()).as_posix()


def infer_category(rel_posix: str) -> str:
    top = rel_posix.split("/", 1)[0] if "/" in rel_posix else ""
    if not top or top.startswith((".", "_")) or top in (SKIP_DIRS | get_skip_dirs()) or top == "past":
        return "기타"
    return top
