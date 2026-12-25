"""Minimal plugin manifest loader and persistent ON/OFF state store for Stratum."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from . import config

PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}$")

VALID_PERMISSIONS = frozenset({
    "vault:read",
    "vault:write",
    "inbox:process",
    "network",
    "shell:open",
    "ui:panel",
    "ui:command",
})

VALID_CONTRIBUTES = frozenset({
    "inbox",
    "ui",
    "commands",
    "worker",
})


class PluginLoader:
    """Discovers plugins/<id>/manifest.json with fault isolation and stores enabled flags in app data."""

    def _read_state(self) -> dict[str, bool]:
        state_file = config.PLUGIN_STATE_FILE
        if not state_file.is_file():
            return {}
        try:
            data = json.loads(state_file.read_text(encoding="utf-8"))
            raw = data.get("enabled") if isinstance(data, dict) else {}
            if not isinstance(raw, dict):
                return {}
            return {str(k): bool(v) for k, v in raw.items()}
        except Exception:
            return {}

    def _write_state(self, enabled_map: dict[str, bool]) -> None:
        state_file = config.PLUGIN_STATE_FILE
        state_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {"enabled": enabled_map}
        tmp = state_file.with_suffix(state_file.suffix + ".tmp_stratum")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
        os.replace(tmp, state_file)

    def _parse_manifest_dir(self, plugin_dir: Path, enabled_map: dict[str, bool]) -> dict[str, Any]:
        folder_id = plugin_dir.name
        manifest_path = plugin_dir / "manifest.json"
        base: dict[str, Any] = {
            "id": folder_id,
            "name": folder_id,
            "version": "",
            "description": "",
            "permissions": [],
            "contributes": {},
            "default_enabled": False,
            "enabled": False,
            "valid": False,
            "error": "",
            "manifest_path": str(manifest_path),
        }

        if not manifest_path.is_file():
            base["error"] = "manifest.json 파일이 없습니다."
            return base

        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            base["error"] = f"manifest.json 파싱 실패: {exc}"
            return base

        if not isinstance(raw, dict):
            base["error"] = "manifest.json 루트는 JSON 객체여야 합니다."
            return base

        plugin_id = str(raw.get("id") or "").strip()
        if not PLUGIN_ID_RE.match(plugin_id):
            base["error"] = "id는 소문자 영문/숫자/하이픈(2~49자) 형식이어야 합니다."
            return base
        if plugin_id != folder_id:
            base["error"] = f"manifest id('{plugin_id}')가 폴더명('{folder_id}')과 일치하지 않습니다."
            return base

        name = str(raw.get("name") or "").strip()
        version = str(raw.get("version") or "").strip()
        if not name or not version:
            base["error"] = "name과 version은 필수 문자열입니다."
            return base

        description = str(raw.get("description") or "").strip()
        permissions_raw = raw.get("permissions", [])
        if not isinstance(permissions_raw, list) or not all(isinstance(p, str) for p in permissions_raw):
            base["error"] = "permissions는 문자열 배열이어야 합니다."
            return base
        unknown_perms = [p for p in permissions_raw if p not in VALID_PERMISSIONS]
        if unknown_perms:
            base["error"] = f"허용되지 않은 권한: {', '.join(unknown_perms)}"
            return base

        contributes_raw = raw.get("contributes", {})
        if not isinstance(contributes_raw, dict):
            base["error"] = "contributes는 JSON 객체여야 합니다."
            return base
        unknown_contribs = [k for k in contributes_raw.keys() if k not in VALID_CONTRIBUTES]
        if unknown_contribs:
            base["error"] = f"허용되지 않은 확장 포인트: {', '.join(unknown_contribs)}"
            return base

        default_enabled = bool(raw.get("default_enabled", False))
        is_enabled = enabled_map.get(plugin_id, default_enabled)

        return {
            "id": plugin_id,
            "name": name,
            "version": version,
            "description": description,
            "permissions": list(dict.fromkeys(permissions_raw)),
            "contributes": contributes_raw,
            "default_enabled": default_enabled,
            "enabled": is_enabled,
            "valid": True,
            "error": "",
            "manifest_path": str(manifest_path),
        }

    def list_plugins(self) -> list[dict[str, Any]]:
        plugins_dir = config.PLUGINS_DIR
        if not plugins_dir.is_dir():
            return []
        enabled_map = self._read_state()
        items: list[dict[str, Any]] = []
        for entry in sorted(plugins_dir.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir() or entry.name.startswith((".", "_")):
                continue
            items.append(self._parse_manifest_dir(entry, enabled_map))
        return items

    def get_plugin(self, plugin_id: str) -> dict[str, Any]:
        for item in self.list_plugins():
            if item["id"] == plugin_id:
                return item
        raise FileNotFoundError(f"Plugin not found: {plugin_id}")

    def set_enabled(self, plugin_id: str, enabled: bool) -> dict[str, Any]:
        plugin = self.get_plugin(plugin_id)
        if enabled and not plugin["valid"]:
            raise ValueError(f"유효하지 않은 플러그인은 활성화할 수 없습니다: {plugin['error']}")
        enabled_map = self._read_state()
        enabled_map[plugin_id] = bool(enabled)
        self._write_state(enabled_map)
        return self.get_plugin(plugin_id)

    def require_permission(self, plugin_id: str, permission: str) -> dict[str, Any]:
        """Ensure plugin is valid, enabled, and declares the required manifest permission."""
        try:
            plugin = self.get_plugin(plugin_id)
        except FileNotFoundError as exc:
            raise ValueError(f"{plugin_id} 플러그인을 찾을 수 없습니다.") from exc
        if not plugin.get("valid") or not plugin.get("enabled"):
            raise ValueError(f"{plugin_id} 플러그인이 비활성화되어 있습니다. 설정에서 활성화하세요.")
        perms = set(plugin.get("permissions") or [])
        if permission not in perms:
            raise PermissionError(f"플러그인 '{plugin_id}'에 '{permission}' 권한이 없습니다.")
        return plugin
