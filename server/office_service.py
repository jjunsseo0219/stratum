"""Service wrapper for the office-converter plugin."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

from . import config
from .inbox_service import InboxService
from .plugin_loader import PluginLoader
from .vault_service import VaultService

OFFICE_PLUGIN_ID = "office-converter"
SUPPORTED_EXTENSIONS = (".hwpx", ".hwp", ".docx", ".pptx", ".xlsx", ".csv")


def _load_office_module() -> Any:
    worker_file = config.PROJECT_ROOT / "plugins" / OFFICE_PLUGIN_ID / "worker" / "converter.py"
    spec = importlib.util.spec_from_file_location("stratum_office_converter_worker", str(worker_file))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load office converter plugin: {worker_file}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class OfficeService:
    """Coordinates inbox/office scanning and pure-Python document-to-Markdown conversion."""

    def __init__(
        self,
        vault_service: VaultService,
        inbox_service: InboxService,
        plugin_loader: PluginLoader,
    ) -> None:
        self.vault_service = vault_service
        self.inbox_service = inbox_service
        self.plugin_loader = plugin_loader
        self._mod: Any = None
        self._worker: Any = None

    def supported_extensions(self) -> tuple[str, ...]:
        return SUPPORTED_EXTENSIONS

    def _is_enabled(self) -> bool:
        try:
            p = self.plugin_loader.get_plugin(OFFICE_PLUGIN_ID)
            return bool(p.get("valid") and p.get("enabled"))
        except FileNotFoundError:
            return False

    def _ensure_enabled(self, permission: str = "inbox:process") -> None:
        self.plugin_loader.require_permission(OFFICE_PLUGIN_ID, permission)

    def _get_worker(self) -> Any:
        self._ensure_enabled("inbox:process")
        if self._mod is None:
            self._mod = _load_office_module()
            self._worker = self._mod.OfficeConverterWorker()
        return self._worker

    def health(self) -> dict[str, Any]:
        if not self._is_enabled():
            return {
                "supported_extensions": list(SUPPORTED_EXTENSIONS),
                "libreoffice_available": False,
                "libreoffice_path": None,
                "plugin_enabled": False,
                "inbox_dir": str(config.INBOX_DIR / "office"),
            }
        info = dict(self._get_worker().health())
        info["plugin_enabled"] = True
        info["inbox_dir"] = str(config.INBOX_DIR / "office")
        return info

    def scan_inbox(self) -> dict[str, Any]:
        self._ensure_enabled("inbox:process")
        return self.inbox_service.scan_plugin_folder(
            OFFICE_PLUGIN_ID,
            allowed_exts=SUPPORTED_EXTENSIONS,
        )

    def convert_item(
        self,
        item_id: str,
        category: str = "",
        render_pdf: bool = True,
    ) -> dict[str, Any]:
        self._ensure_enabled("vault:write")
        worker = self._get_worker()
        item = self.inbox_service.get_item(item_id)
        src_path = Path(str(item.get("inbox_path") or item.get("original_path") or ""))
        if not src_path.is_file():
            raise FileNotFoundError(f"원본 문서를 찾을 수 없습니다: {src_path}")

        res = worker.convert_to_vault(
            src_path=src_path,
            sha256=str(item.get("sha256") or ""),
            vault_service=self.vault_service,
            category=category,
            render_pdf=render_pdf,
        )
        updated = self.inbox_service.update_item(
            item_id,
            {
                "status": "converted",
                "output_note_path": res["output_note_path"],
                "compressed_pdf_path": res["pdf_cache_path"],
                "source_format": res["source_format"],
                "char_count": res["char_count"],
                "target_category": res["category"],
            },
        )
        return {"ok": True, "item": updated, "conversion": res}

    def submit_and_convert(
        self,
        file_path: str,
        category: str = "",
        render_pdf: bool = True,
    ) -> dict[str, Any]:
        self._ensure_enabled("inbox:process")
        sub = self.inbox_service.submit_file(file_path, plugin_id=OFFICE_PLUGIN_ID, copy_to_inbox=True)
        item = sub["item"]
        if sub["duplicate"] and item.get("status") == "converted":
            return {"ok": True, "duplicate": True, "item": item, "conversion": None}
        res = self.convert_item(item["id"], category=category, render_pdf=render_pdf)
        res["duplicate"] = bool(sub["duplicate"])
        return res
