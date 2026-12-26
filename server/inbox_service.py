"""Core inbox/ queue with SHA-256 content deduplication for Stratum."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config

PLUGIN_SUBDIRS = {
    "exam-analyzer": "exam",
    "office-converter": "office",
}

PLUGIN_ALLOWED_EXTS: dict[str, frozenset[str]] = {
    "exam-analyzer": frozenset({".pdf", ".png", ".jpg", ".jpeg", ".webp"}),
    "office-converter": frozenset({".hwpx", ".hwp", ".docx", ".pptx", ".xlsx", ".csv"}),
}
ALL_ALLOWED_EXTS = frozenset().union(*PLUGIN_ALLOWED_EXTS.values())


def _allowed_exts_for_plugin(plugin_id: str) -> frozenset[str]:
    pid = (plugin_id or "").strip().lower()
    return PLUGIN_ALLOWED_EXTS.get(pid, ALL_ALLOWED_EXTS)


def compute_file_sha256(fp: Path) -> str:
    """Stream-hash a file in 64KB chunks."""
    digest = hashlib.sha256()
    with fp.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _plugin_subdir(plugin_id: str) -> str:
    pid = (plugin_id or "").strip().lower()
    if pid in PLUGIN_SUBDIRS:
        return PLUGIN_SUBDIRS[pid]
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", pid).strip("-")
    return cleaned or "general"


class InboxService:
    """Manages pure-JSON inbox queue metadata and SHA-256 dedup outside the git vault."""

    def __init__(self, plugin_loader: Any = None) -> None:
        self.plugin_loader = plugin_loader

    def _allowed_exts(self, plugin_id: str) -> frozenset[str]:
        if self.plugin_loader is not None and hasattr(self.plugin_loader, "get_inbox_config"):
            cfg = self.plugin_loader.get_inbox_config(plugin_id)
            if cfg and cfg.get("allowed_extensions"):
                return frozenset(str(e).lower() for e in cfg["allowed_extensions"])
        return _allowed_exts_for_plugin(plugin_id)

    def _subdir(self, plugin_id: str) -> str:
        if self.plugin_loader is not None and hasattr(self.plugin_loader, "get_inbox_config"):
            cfg = self.plugin_loader.get_inbox_config(plugin_id)
            if cfg and cfg.get("subdir"):
                return str(cfg["subdir"])
        return _plugin_subdir(plugin_id)

    def _read_index(self) -> dict[str, Any]:
        index_file = config.INBOX_INDEX_FILE
        if not index_file.is_file():
            return {"items": []}
        try:
            data = json.loads(index_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                return {"items": data["items"]}
        except Exception:
            pass
        return {"items": []}

    def _write_index(self, data: dict[str, Any]) -> None:
        index_file = config.INBOX_INDEX_FILE
        index_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = index_file.with_suffix(index_file.suffix + ".tmp_stratum")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
        os.replace(tmp, index_file)

    def submit_file(
        self,
        file_path: str,
        plugin_id: str = "exam-analyzer",
        copy_to_inbox: bool = True,
    ) -> dict[str, Any]:
        _ = copy_to_inbox  # Files must already reside inside INBOX_DIR (use stage_uploaded_file or native picker).
        allowed_exts = self._allowed_exts(plugin_id)
        src = config.resolve_inbox_path(
            file_path,
            must_exist=True,
            allowed_extensions=allowed_exts,
        )

        sha256 = compute_file_sha256(src)
        index = self._read_index()
        items: list[dict[str, Any]] = index["items"]

        for existing in items:
            if existing.get("sha256") == sha256:
                return {
                    "ok": True,
                    "duplicate": True,
                    "sha256": sha256,
                    "item": existing,
                    "message": f"이미 등록된 동일 파일입니다 ({existing.get('filename', src.name)}).",
                }

        subdir = self._subdir(plugin_id)
        inbox_path = str(src)

        now = _now_iso()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        item: dict[str, Any] = {
            "id": f"inb_{stamp}_{uuid.uuid4().hex[:8]}",
            "sha256": sha256,
            "plugin_id": (plugin_id or "exam-analyzer").strip() or "exam-analyzer",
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
        items.append(item)
        self._write_index(index)
        return {
            "ok": True,
            "duplicate": False,
            "sha256": sha256,
            "item": item,
        }

    def stage_uploaded_file(
        self,
        filename: str,
        temp_file: Path,
        plugin_id: str = "exam-analyzer",
    ) -> dict[str, Any]:
        """Safely stage a streamed upload into INBOX_DIR/<subdir>/ and register it in the queue."""
        raw_name = Path(str(filename or "").replace("\\", "/")).name
        cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", raw_name).strip(" .")
        if not cleaned or cleaned.startswith("."):
            raise ValueError("Invalid upload filename")
        if config.is_sensitive_path(cleaned):
            raise PermissionError("Sensitive file submission blocked")
        ext = Path(cleaned).suffix.lower()
        allowed_exts = self._allowed_exts(plugin_id)
        if ext not in allowed_exts:
            raise ValueError(f"Unsupported file extension for {plugin_id}: {ext}")

        sha256 = compute_file_sha256(temp_file)
        for existing in self._read_index()["items"]:
            if existing.get("sha256") == sha256:
                return {
                    "ok": True,
                    "duplicate": True,
                    "sha256": sha256,
                    "item": existing,
                    "message": f"이미 등록된 동일 파일입니다 ({existing.get('filename', cleaned)}).",
                }

        subdir = self._subdir(plugin_id)
        target_dir = (config.INBOX_DIR.resolve() / subdir).resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(cleaned).stem or "upload"
        dest = (target_dir / cleaned).resolve()
        dest.relative_to(target_dir)
        if dest.exists():
            dest = (target_dir / f"{stem}_{sha256[:8]}{ext}").resolve()
            dest.relative_to(target_dir)
        shutil.copy2(str(temp_file), str(dest))
        return self.submit_file(str(dest), plugin_id=plugin_id, copy_to_inbox=False)

    def list_items(self, status: str = "all", plugin_id: str = "") -> list[dict[str, Any]]:
        norm_status = (status or "all").strip().lower()
        norm_plugin = (plugin_id or "").strip().lower()
        items = self._read_index()["items"]
        out: list[dict[str, Any]] = []
        for item in items:
            if norm_status != "all" and str(item.get("status", "")).lower() != norm_status:
                continue
            if norm_plugin and str(item.get("plugin_id", "")).lower() != norm_plugin:
                continue
            out.append(item)
        out.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
        return out

    def get_item(self, item_id: str) -> dict[str, Any]:
        for item in self._read_index()["items"]:
            if item.get("id") == item_id:
                return item
        raise FileNotFoundError(f"Inbox item not found: {item_id}")

    def update_item(self, item_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        index = self._read_index()
        items: list[dict[str, Any]] = index["items"]
        for i, item in enumerate(items):
            if item.get("id") == item_id:
                updated = {**item, **updates, "updated_at": _now_iso()}
                items[i] = updated
                self._write_index(index)
                return updated
        raise FileNotFoundError(f"Inbox item not found: {item_id}")

    def scan_plugin_folder(
        self,
        plugin_id: str = "exam-analyzer",
        allowed_exts: tuple[str, ...] = (".pdf", ".png", ".jpg", ".jpeg", ".webp"),
    ) -> dict[str, Any]:
        subdir = self._subdir(plugin_id)
        target_dir = config.INBOX_DIR.resolve() / subdir
        if not target_dir.is_dir():
            return {"scanned": 0, "added": [], "duplicates": [], "scan_dir": str(target_dir)}

        norm_exts = {e.lower() for e in allowed_exts}
        added: list[dict[str, Any]] = []
        duplicates: list[dict[str, Any]] = []
        scanned = 0

        for entry in sorted(target_dir.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_file():
                continue
            if entry.name.startswith((".", "_")) or entry.name.lower() == "desktop.ini":
                continue
            if entry.suffix.lower() not in norm_exts:
                continue
            if config.is_sensitive_name(entry.name):
                continue
            scanned += 1
            res = self.submit_file(str(entry), plugin_id=plugin_id, copy_to_inbox=False)
            if res["duplicate"]:
                duplicates.append(res["item"])
            else:
                added.append(res["item"])

        return {
            "scanned": scanned,
            "added": added,
            "duplicates": duplicates,
            "scan_dir": str(target_dir),
        }
