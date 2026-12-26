"""Pending edit proposal store (propose_edit contract) for Stratum."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config
from .vault_service import VaultService, compute_unified_diff

PROPOSAL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{3,80}$")


class ConflictError(RuntimeError):
    """Raised when the target note changed after a proposal was created."""


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _is_windows() -> bool:
    return os.name == "nt"


def _mirror_proposal_backup(fp: Path, raw_json: str) -> None:
    """Best-effort mirror of a proposal JSON record to the audit backup directory."""
    backup_dir = config.PROPOSALS_BACKUP_DIR
    explicit_env = bool(os.environ.get("STRATUM_PROPOSALS_BACKUP_DIR", "").strip())
    try:
        # Avoid creating folders on an unmounted default drive letter unless explicitly configured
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


class ProposalStore:
    """Stores agent/MCP edit proposals as pure JSON files outside the vault."""

    def __init__(self, vault: VaultService) -> None:
        self.vault = vault
        self._cache_lock = threading.Lock()
        self._cache_dir = ""
        self._meta_cache: dict[str, tuple[int, dict[str, Any]]] = {}

    def _sync_cache_dir(self, proposals_dir: Path) -> None:
        cur_dir = str(proposals_dir)
        if self._cache_dir != cur_dir:
            self._meta_cache.clear()
            self._cache_dir = cur_dir

    def _cache_record(self, proposals_dir: Path, filename: str, mtime_ns: int, record: dict[str, Any]) -> dict[str, Any]:
        summary = self.to_summary(record)
        with self._cache_lock:
            self._sync_cache_dir(proposals_dir)
            self._meta_cache[filename] = (int(mtime_ns), summary)
        return summary

    def _proposal_path(self, proposal_id: str) -> Path:
        if not PROPOSAL_ID_RE.match(proposal_id):
            raise ValueError("Invalid proposal id")
        proposals_dir = config.PROPOSALS_DIR
        fp = (proposals_dir / f"{proposal_id}.json").resolve()
        try:
            fp.relative_to(proposals_dir.resolve())
        except ValueError as exc:
            raise ValueError("Invalid proposal path") from exc
        return fp

    def _write_record(self, record: dict[str, Any]) -> None:
        proposals_dir = config.PROPOSALS_DIR
        proposals_dir.mkdir(parents=True, exist_ok=True)
        fp = self._proposal_path(record["id"])
        raw_json = json.dumps(record, ensure_ascii=False, indent=2)
        tmp = fp.with_suffix(fp.suffix + ".tmp_stratum")
        tmp.write_text(raw_json, encoding="utf-8", newline="\n")
        os.replace(tmp, fp)
        try:
            st = fp.stat()
            self._cache_record(proposals_dir, fp.name, int(st.st_mtime_ns), record)
        except OSError:
            pass
        _mirror_proposal_backup(fp, raw_json)

    def _read_record(self, proposal_id: str) -> dict[str, Any]:
        fp = self._proposal_path(proposal_id)
        if not fp.is_file():
            raise FileNotFoundError(f"Proposal not found: {proposal_id}")
        return json.loads(fp.read_text(encoding="utf-8"))

    @staticmethod
    def to_summary(record: dict[str, Any]) -> dict[str, Any]:
        status = str(record.get("status") or "")
        decided_by = str(record.get("decided_by") or "")
        if not decided_by:
            if record.get("auto_approved"):
                decided_by = "auto"
            elif status in ("accepted", "rejected"):
                decided_by = "user"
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
            "risk_evaluated": bool(record.get("risk_evaluated", False)),
            "auto_approved": bool(record.get("auto_approved", False)),
            "decided_by": decided_by,
            "decided_at": str(record.get("decided_at") or ""),
            "user_modified": bool(record.get("user_modified", False)),
            "user_edit_stats": record.get("user_edit_stats") or {"added": 0, "removed": 0},
        }

    def create_proposal(
        self,
        rel_path: str,
        proposed_content: str,
        reason: str = "",
        source: str = "mcp",
        require_review: bool = False,
    ) -> dict[str, Any]:
        abs_path = config.resolve_vault_path(rel_path, must_exist=False)
        if abs_path.suffix.lower() != ".md":
            raise ValueError("Only markdown files are supported for edit proposals")
        if config.is_sensitive_name(abs_path.name):
            raise PermissionError("Sensitive file proposal blocked")

        rel = config.to_rel_posix(abs_path)
        if abs_path.is_file():
            base_content = abs_path.read_text(encoding="utf-8", errors="replace")
            base_sha = _sha256_text(base_content)
        else:
            base_content = ""
            base_sha = ""

        diff = compute_unified_diff(
            base_content,
            proposed_content,
            from_label="현재 버전",
            to_label="제안 버전",
        )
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
            "proposed_content": proposed_content,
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
        self._write_record(record)
        return record

    def update_record(self, proposal_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        record = self._read_record(proposal_id)
        record.update(updates)
        record["updated_at"] = _now_iso()
        self._write_record(record)
        return record

    def list_proposals(self, status: str = "pending", include_content: bool = False) -> list[dict[str, Any]]:
        proposals_dir = config.PROPOSALS_DIR
        if not proposals_dir.is_dir():
            with self._cache_lock:
                self._sync_cache_dir(proposals_dir)
                self._meta_cache.clear()
            return []
        norm_status = (status or "pending").strip().lower()
        items: list[dict[str, Any]] = []
        live_names: set[str] = set()
        dir_str = str(proposals_dir)

        try:
            with os.scandir(dir_str) as it:
                entries = [e for e in it if e.name.endswith(".json") and e.is_file(follow_symlinks=False)]
        except OSError:
            return []

        with self._cache_lock:
            self._sync_cache_dir(proposals_dir)

        for entry in entries:
            fname = entry.name
            live_names.add(fname)
            try:
                mtime_ns = int(entry.stat(follow_symlinks=False).st_mtime_ns)
            except OSError:
                continue

            cached_summary: dict[str, Any] | None = None
            with self._cache_lock:
                cached = self._meta_cache.get(fname)
                if cached is not None and cached[0] == mtime_ns:
                    cached_summary = cached[1]

            if cached_summary is not None:
                if norm_status != "all" and cached_summary.get("status") != norm_status:
                    continue
                if include_content:
                    try:
                        rec = json.loads(Path(entry.path).read_text(encoding="utf-8"))
                        items.append(rec)
                    except Exception:
                        continue
                else:
                    items.append(dict(cached_summary))
                continue

            try:
                rec = json.loads(Path(entry.path).read_text(encoding="utf-8"))
            except Exception:
                continue
            summary = self._cache_record(proposals_dir, fname, mtime_ns, rec)
            if norm_status != "all" and summary.get("status") != norm_status:
                continue
            items.append(rec if include_content else dict(summary))

        with self._cache_lock:
            if self._cache_dir == dir_str:
                stale = [k for k in self._meta_cache if k not in live_names]
                for k in stale:
                    self._meta_cache.pop(k, None)

        items.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
        return items

    def get_proposal(self, proposal_id: str) -> dict[str, Any]:
        return self._read_record(proposal_id)

    def accept_proposal(
        self,
        proposal_id: str,
        force: bool = False,
        auto_approved: bool = False,
        resolution_note: str = "",
        decided_by: str = "",
        note: str = "",
        final_content: str | None = None,
    ) -> dict[str, Any]:
        record = self._read_record(proposal_id)
        if record.get("status") != "pending":
            raise ValueError(f"Proposal is already {record.get('status')}")

        rel = str(record["path"])
        abs_path = config.resolve_vault_path(rel, must_exist=False)
        if config.is_sensitive_name(abs_path.name):
            raise PermissionError("Sensitive file write blocked")

        if abs_path.is_file():
            cur_sha = _sha256_text(abs_path.read_text(encoding="utf-8", errors="replace"))
        else:
            cur_sha = ""

        expected_sha = str(record.get("base_sha256") or "")
        if not force and cur_sha != expected_sha:
            raise ConflictError("제안 생성 이후 원본 노트가 변경되었습니다. 최신 내용으로 다시 확인하거나 force=true로 덮어쓰세요.")

        proposed_str = str(record["proposed_content"])
        actual_content = proposed_str if final_content is None else str(final_content)
        user_modified = final_content is not None and actual_content != proposed_str

        if user_modified:
            user_diff = compute_unified_diff(
                proposed_str,
                actual_content,
                from_label="AI 제안 원안",
                to_label="최종 반영본",
            )
            user_edit_diff_lines = user_diff["diff_lines"]
            user_edit_stats = user_diff["stats"]
        else:
            user_edit_diff_lines = []
            user_edit_stats = {"added": 0, "removed": 0}

        save_res = self.vault.save_note(
            rel,
            actual_content,
            record_recovery=True,
            force_snapshot=True,
        )
        now = _now_iso()
        record["status"] = "accepted"
        record["auto_approved"] = bool(auto_approved)
        record["decided_by"] = "auto" if (auto_approved or decided_by == "auto") else "user"
        record["decided_at"] = now
        record["updated_at"] = now
        record["final_content"] = actual_content
        record["user_modified"] = user_modified
        record["user_edit_diff_lines"] = user_edit_diff_lines
        record["user_edit_stats"] = user_edit_stats

        clean_note = (note or resolution_note or "").strip()
        if clean_note:
            record["resolution_note"] = clean_note
        elif auto_approved:
            record["resolution_note"] = "auto-approved"
        elif user_modified:
            record["resolution_note"] = "accepted with user edits"
        elif force and cur_sha != expected_sha:
            record["resolution_note"] = "force accepted"
        else:
            record["resolution_note"] = "accepted"
        self._write_record(record)
        return {"proposal": self.to_summary(record), "save": save_res}

    def reject_proposal(self, proposal_id: str, note: str = "", decided_by: str = "user") -> dict[str, Any]:
        record = self._read_record(proposal_id)
        if record.get("status") != "pending":
            raise ValueError(f"Proposal is already {record.get('status')}")
        now = _now_iso()
        record["status"] = "rejected"
        record["decided_by"] = "auto" if decided_by == "auto" else "user"
        record["decided_at"] = now
        record["updated_at"] = now
        record["resolution_note"] = (note or "").strip()
        self._write_record(record)
        return {"proposal": self.to_summary(record)}
