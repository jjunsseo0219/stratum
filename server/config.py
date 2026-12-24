"""Configuration and safe path resolution for Stratum backend."""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_VAULT_ROOT = str(Path.home() / "stratum-vault")
DEFAULT_LOG_DIR = str(Path.home() / ".stratum" / "rag")


def get_app_data_dir() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(
        os.environ.get("STRATUM_APP_DATA_DIR", str(Path(local_app_data) / "stratum"))
    ).resolve()


VAULT_ROOT = Path(os.environ.get("STRATUM_VAULT", DEFAULT_VAULT_ROOT)).resolve()
LOG_DIR = Path(os.environ.get("STRATUM_LOG_DIR", DEFAULT_LOG_DIR)).resolve()
AUTH_TOKEN = os.environ.get("STRATUM_TOKEN", "").strip()

APP_DATA_DIR = get_app_data_dir()
DEFAULT_INBOX_DIR = str(APP_DATA_DIR / "inbox")
DEFAULT_HANDOFF_DIR = str(APP_DATA_DIR / "handoff")
DEFAULT_PROPOSALS_BACKUP_DIR = str(APP_DATA_DIR / "audit" / "proposals")
RECOVERY_DIR = Path(
    os.environ.get("STRATUM_RECOVERY_DIR", str(APP_DATA_DIR / "recovery"))
).resolve()
PROPOSALS_DIR = Path(
    os.environ.get("STRATUM_PROPOSALS_DIR", str(APP_DATA_DIR / "proposals"))
).resolve()
PROPOSALS_BACKUP_DIR = Path(
    os.environ.get("STRATUM_PROPOSALS_BACKUP_DIR", DEFAULT_PROPOSALS_BACKUP_DIR)
).resolve()
PLUGIN_STATE_FILE = Path(
    os.environ.get("STRATUM_PLUGIN_STATE_FILE", str(APP_DATA_DIR / "plugin-state.json"))
).resolve()
PLUGINS_DIR = Path(
    os.environ.get("STRATUM_PLUGINS_DIR", str(PROJECT_ROOT / "plugins"))
).resolve()
INBOX_DIR = Path(
    os.environ.get("STRATUM_INBOX_DIR", DEFAULT_INBOX_DIR)
).resolve()
INBOX_INDEX_FILE = Path(
    os.environ.get("STRATUM_INBOX_INDEX_FILE", str(APP_DATA_DIR / "inbox-index.json"))
).resolve()
CHAT_DIR = Path(
    os.environ.get("STRATUM_CHAT_DIR", str(APP_DATA_DIR / "chat"))
).resolve()
CHAT_CONFIG_FILE = Path(
    os.environ.get("STRATUM_CHAT_CONFIG_FILE", str(APP_DATA_DIR / "chat-config.json"))
).resolve()
HANDOFF_DIR = Path(
    os.environ.get("STRATUM_HANDOFF_DIR", DEFAULT_HANDOFF_DIR)
).resolve()
AUTOMATION_CONFIG_FILE = Path(
    os.environ.get("STRATUM_AUTOMATION_CONFIG_FILE", str(APP_DATA_DIR / "automation-config.json"))
).resolve()
AUTOMATION_LOG_FILE = Path(
    os.environ.get("STRATUM_AUTOMATION_LOG_FILE", str(APP_DATA_DIR / "automation-log.jsonl"))
).resolve()

# Only allow writing/reading real queue.db embeddings when explicitly opted in via STRATUM_USE_RAG=1.
USE_REAL_RAG = os.environ.get("STRATUM_USE_RAG", "").strip() == "1"

SKIP_DIRS = {
    ".git",
    ".obsidian",
    ".raw",
    ".archive",
    ".sub",
    "node_modules",
    "__pycache__",
    "대화기록",
}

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
    ignored = SKIP_DIRS | {"past"}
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

SENSITIVE_KEYWORDS = ("2fa", "비밀번호", "password", "secret", "credential", "백업_코드")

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


def resolve_vault_path(rel_path: str, must_exist: bool = False) -> Path:
    """Resolve a vault-relative posix path strictly inside VAULT_ROOT."""
    if rel_path is None:
        raise ValueError("Missing path")
    cleaned = rel_path.replace("\\", "/").lstrip("/").strip()
    if not cleaned or "\x00" in cleaned:
        raise ValueError("Invalid path")
    candidate = (VAULT_ROOT / cleaned).resolve()
    try:
        candidate.relative_to(VAULT_ROOT)
    except ValueError as exc:
        raise ValueError("Path traversal rejected") from exc
    if must_exist and not candidate.exists():
        raise FileNotFoundError(f"Not found: {cleaned}")
    return candidate


def to_rel_posix(abs_path: Path | str) -> str:
    """Convert an absolute path inside VAULT_ROOT to a posix relative string."""
    p = Path(abs_path).resolve()
    return p.relative_to(VAULT_ROOT).as_posix()


def is_sensitive_name(filename: str) -> bool:
    low = filename.lower()
    return any(kw in low for kw in SENSITIVE_KEYWORDS)


def infer_category(rel_posix: str) -> str:
    top = rel_posix.split("/", 1)[0] if "/" in rel_posix else ""
    if not top or top.startswith((".", "_")) or top in SKIP_DIRS or top == "past":
        return "기타"
    return top
