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
        self._store = _load_kanban_store()

    def _ensure_enabled(self) -> None:
        try:
            p = self.plugin_loader.get_plugin(HANDOFF_PLUGIN_ID)
        except FileNotFoundError as exc:
            raise ValueError("pickle-handoff 플러그인을 찾을 수 없습니다.") from exc
        if not p.get("valid") or not p.get("enabled"):
            raise ValueError("pickle-handoff 플러그인이 비활성화되어 있습니다. 설정에서 활성화하세요.")

    def schema(self) -> dict[str, list[str]]:
        return self._store.schema()

    def list_cards(self, status: str = "", assignee: str = "", area: str = "") -> list[dict[str, Any]]:
        return self._store.list_cards(status=status, assignee=assignee, area=area)

    def count_review_needed(self) -> int:
        return len(self._store.list_cards(status="확인 필요"))

    def get_card(self, card_id: str) -> dict[str, Any]:
        return self._store.get_card(card_id)

    def create_card(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._ensure_enabled()
        return self._store.create_card(
            title=str(payload.get("title") or payload.get("작업") or ""),
            assignee=str(payload.get("assignee") or payload.get("담당") or "에이전트 B"),
            status=str(payload.get("status") or payload.get("상태") or "대기"),
            area=str(payload.get("area") or payload.get("영역") or "로컬 위키"),
            priority=str(payload.get("priority") or payload.get("우선순위") or "보통"),
            summary=str(payload.get("summary") or payload.get("요약") or ""),
            link=str(payload.get("link") or payload.get("관련 링크") or ""),
            due_date=str(payload.get("due_date") or payload.get("마감일") or ""),
            body=str(payload.get("body") or ""),
            box=str(payload.get("box") or ""),
            source=str(payload.get("source") or "gemini"),
        )

    def update_card(self, card_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self._ensure_enabled()
        return self._store.update_card(card_id, payload)

    def delete_card(self, card_id: str) -> dict[str, Any]:
        self._ensure_enabled()
        return self._store.delete_card(card_id)
