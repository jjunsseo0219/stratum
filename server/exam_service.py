"""Service wrapper for the exam-analyzer plugin (scan, analyze+compress, approve)."""

from __future__ import annotations

import importlib.util
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config
from .inbox_service import InboxService
from .plugin_loader import PluginLoader
from .rag_bridge import RagBridge
from .vault_service import VaultService

EXAM_PLUGIN_ID = "exam-analyzer"


def _load_exam_worker() -> Any:
    worker_file = config.PROJECT_ROOT / "plugins" / EXAM_PLUGIN_ID / "worker" / "analyzer.py"
    spec = importlib.util.spec_from_file_location("stratum_exam_analyzer_worker", str(worker_file))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load exam analyzer plugin: {worker_file}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.ExamAnalyzerWorker()


class ExamService:
    """Coordinates inbox/exam scanning, PDF compression/draft generation, and approval."""

    def __init__(
        self,
        vault_service: VaultService,
        rag_bridge: RagBridge,
        inbox_service: InboxService,
        plugin_loader: PluginLoader,
        chat_service: Any = None,
    ) -> None:
        self.vault_service = vault_service
        self.rag_bridge = rag_bridge
        self.inbox_service = inbox_service
        self.plugin_loader = plugin_loader
        self.chat_service = chat_service
        self._worker: Any = None

    def _ensure_enabled(self, permission: str = "inbox:process") -> None:
        self.plugin_loader.require_permission(EXAM_PLUGIN_ID, permission)

    def _get_worker(self) -> Any:
        self._ensure_enabled("inbox:process")
        if self._worker is None:
            self._worker = _load_exam_worker()
        return self._worker

    def scan_inbox(self) -> dict[str, Any]:
        self._ensure_enabled("inbox:process")
        return self.inbox_service.scan_plugin_folder(EXAM_PLUGIN_ID)

    def analyze_item(
        self,
        item_id: str,
        dpi: int = 165,
        jpeg_quality: int = 75,
        allow_cli: bool = True,
    ) -> dict[str, Any]:
        self._ensure_enabled("vault:write")
        worker = self._get_worker()
        item = self.inbox_service.get_item(item_id)
        src_path = Path(str(item.get("inbox_path") or item.get("original_path") or ""))
        if not src_path.is_file():
            raise FileNotFoundError(f"원본 시험지 파일을 찾을 수 없습니다: {src_path}")

        res = worker.analyze_to_vault(
            src_path=src_path,
            sha256=str(item.get("sha256") or ""),
            vault_service=self.vault_service,
            rag_bridge=self.rag_bridge,
            chat_service=self.chat_service,
            dpi=dpi,
            jpeg_quality=jpeg_quality,
            allow_cli=allow_cli,
        )
        updated = self.inbox_service.update_item(
            item_id,
            {
                "status": "review_needed",
                "output_note_path": res["output_note_path"],
                "compressed_pdf_path": res["compressed_pdf_path"],
                "original_bytes": res["original_bytes"],
                "compressed_bytes": res["compressed_bytes"],
                "saved_percent": res["saved_percent"],
                "page_count": res["total_pages"],
                "analysis_mode": res["analysis_mode"],
            },
        )
        return {"ok": True, "item": updated, "analysis": res}

    def submit_and_analyze(
        self,
        file_path: str,
        dpi: int = 165,
        jpeg_quality: int = 75,
        allow_cli: bool = True,
    ) -> dict[str, Any]:
        self._ensure_enabled("inbox:process")
        sub = self.inbox_service.submit_file(file_path, plugin_id=EXAM_PLUGIN_ID, copy_to_inbox=True)
        item = sub["item"]
        if sub["duplicate"] and item.get("status") in ("review_needed", "approved"):
            return {"ok": True, "duplicate": True, "item": item, "analysis": None}
        res = self.analyze_item(item["id"], dpi=dpi, jpeg_quality=jpeg_quality, allow_cli=allow_cli)
        res["duplicate"] = bool(sub["duplicate"])
        return res

    def approve_item(self, item_id: str) -> dict[str, Any]:
        self._ensure_enabled("vault:write")
        item = self.inbox_service.get_item(item_id)
        note_rel = str(item.get("output_note_path") or "").strip()
        if not note_rel:
            raise ValueError("연결된 분석 노트가 없습니다.")

        abs_note = config.resolve_vault_path(note_rel, must_exist=True, allowed_extensions={".md"})
        raw = abs_note.read_text(encoding="utf-8", errors="replace")
        fm_match = re.match(r"^---\r?\n([\s\S]*?)\r?\n---(\r?\n|$)", raw)
        if fm_match:
            fm_block = fm_match.group(1)
            if re.search(r"(?m)^status\s*:", fm_block):
                new_fm = re.sub(r"(?m)^status\s*:\s*.*$", "status: 확정", fm_block)
            else:
                new_fm = fm_block + "\nstatus: 확정"
            updated_text = f"---\n{new_fm}\n---{fm_match.group(2)}{raw[fm_match.end():]}"
        else:
            updated_text = f"---\nstatus: 확정\n---\n\n{raw}"

        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        updated_text = updated_text.rstrip() + f"\n- **{stamp}**: 좌우 대조 검수 승인 (`확정`).\n"

        self.vault_service.save_note(note_rel, updated_text, record_recovery=True, force_snapshot=True)
        updated_item = self.inbox_service.update_item(item_id, {"status": "approved"})
        return {"ok": True, "item": updated_item, "note_path": note_rel}
