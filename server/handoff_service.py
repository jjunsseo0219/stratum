"""Service wrapper for the pickle-handoff Kanban plugin."""

from __future__ import annotations

import importlib.util
from typing import Any

from . import config
from .plugin_loader import PluginLoader

HANDOFF_PLUGIN_ID = "pickle-handoff"


def _load_kanban_store() -> Any:
    worker_file = config.PROJECT_ROOT / "plugins" / HANDOFF_PLUGIN_ID / "worker" / "kanban.py"
    spec = importlib.util.spec_from_file_location("stratum_pickle_handoff_kanban", str(worker_file))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load handoff plugin: {worker_file}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.HandoffKanbanStore()


class HandoffService:
    """Manages Google Drive handoff/{from-gemini,from-pickle,done} cards via pickle-handoff plugin."""

    def __init__(self, plugin_loader: PluginLoader) -> None:
        self.plugin_loader = plugin_loader
        self._store: Any = None

    def _is_enabled(self) -> bool:
        try:
            p = self.plugin_loader.get_plugin(HANDOFF_PLUGIN_ID)
            return bool(p.get("valid") and p.get("enabled"))
        except FileNotFoundError:
            return False

    def _ensure_enabled(self, permission: str = "vault:read") -> None:
        self.plugin_loader.require_permission(HANDOFF_PLUGIN_ID, permission)

    def _get_store(self, permission: str = "vault:read") -> Any:
        self._ensure_enabled(permission)
        if self._store is None:
            self._store = _load_kanban_store()
        return self._store

    def schema(self) -> dict[str, list[str]]:
        if not self._is_enabled():
            return {
                "boxes": ["from-gemini", "from-pickle", "done"],
                "assignees": ["에이전트 B", "에이전트 A", "사용자"],
                "statuses": ["대기", "에이전트 B 진행 중", "에이전트 A 진행 중", "확인 필요", "완료"],
                "areas": ["일반", "문서·위키", "프로젝트", "자동화", "기타"],
                "priorities": ["높음", "보통", "낮음"],
            }
        return self._get_store("vault:read").schema()

    def list_cards(self, status: str = "", assignee: str = "", area: str = "") -> list[dict[str, Any]]:
        return self._get_store("vault:read").list_cards(status=status, assignee=assignee, area=area)

    def count_review_needed(self) -> int:
        if not self._is_enabled():
            return 0
        return len(self._get_store("vault:read").list_cards(status="확인 필요"))

    def get_card(self, card_id: str) -> dict[str, Any]:
        return self._get_store("vault:read").get_card(card_id)

    def create_card(self, payload: dict[str, Any]) -> dict[str, Any]:
        store = self._get_store("vault:write")
        return store.create_card(
            title=str(payload.get("title") or payload.get("작업") or ""),
            assignee=str(payload.get("assignee") or payload.get("담당") or "에이전트 B"),
            status=str(payload.get("status") or payload.get("상태") or "대기"),
            area=str(payload.get("area") or payload.get("영역") or "문서·위키"),
            priority=str(payload.get("priority") or payload.get("우선순위") or "보통"),
            summary=str(payload.get("summary") or payload.get("요약") or ""),
            link=str(payload.get("link") or payload.get("관련 링크") or ""),
            due_date=str(payload.get("due_date") or payload.get("마감일") or ""),
            body=str(payload.get("body") or ""),
            box=str(payload.get("box") or ""),
            source=str(payload.get("source") or "gemini"),
        )

    def update_card(self, card_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._get_store("vault:write").update_card(card_id, payload)

    def delete_card(self, card_id: str) -> dict[str, Any]:
        return self._get_store("vault:write").delete_card(card_id)
