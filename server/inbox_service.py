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
        raw_path = (file_path or "").strip()
        if not raw_path or "\x00" in raw_path:
            raise ValueError("Invalid file_path")
        src = Path(raw_path).expanduser().resolve()
        if not src.exists():
            raise FileNotFoundError(f"File not found: {src}")
        if not src.is_file():
            raise ValueError(f"Not a file: {src}")
        if config.is_sensitive_name(src.name):
            raise PermissionError("Sensitive file submission blocked")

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

        subdir = _plugin_subdir(plugin_id)
        inbox_root = config.INBOX_DIR.resolve()
        already_in_inbox = False
        try:
            src.relative_to(inbox_root)
            already_in_inbox = True
        except ValueError:
            already_in_inbox = False

        if copy_to_inbox and not already_in_inbox:
            target_dir = inbox_root / subdir
            target_dir.mkdir(parents=True, exist_ok=True)
            dest = target_dir / src.name
            if dest.exists():
                dest = target_dir / f"{src.stem}_{sha256[:8]}{src.suffix}"
            shutil.copy2(str(src), str(dest))
            inbox_path = str(dest.resolve())
        else:
            inbox_path = str(src)

        now = _now_iso()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        item: dict[str, Any] = {
            "id": f"inb_{stamp}_{uuid.uuid4().hex[:8]}",
            "sha256": sha256,
            "plugin_id": (plugin_id or "exam-analyzer").strip() or "exam-analyzer",
            "subdir": subdir,
            "filename": Path(inbox_path).name,
            "original_path": str(src),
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
        subdir = _plugin_subdir(plugin_id)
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
