"""Minimal plugin manifest loader and persistent ON/OFF state store for Stratum."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path, PureWindowsPath
from typing import Any

from . import config

PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}$")
MAX_PLUGIN_ZIP_ENTRIES = 500
MAX_PLUGIN_ZIP_UNCOMPRESSED_BYTES = 50 * 1024 * 1024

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

VALID_ENTRY_KEYS = frozenset({
    "backend",
    "mcp",
})


def _validate_rel_entry(raw_val: Any, key: str) -> str:
    if not isinstance(raw_val, str) or not raw_val.strip():
        raise ValueError(f"entry.{key} must be a non-empty relative path string.")
    norm = raw_val.strip().replace("\\", "/")
    if norm.startswith("/") or "\x00" in norm:
        raise ValueError(f"entry.{key} cannot be an absolute path.")
    wp = PureWindowsPath(raw_val.strip())
    if wp.is_absolute() or wp.drive:
        raise ValueError(f"entry.{key} cannot include a drive letter or absolute path.")
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p == ".." for p in parts):
        raise ValueError(f"entry.{key} cannot reference parent directories (..).")
    return "/".join(parts)


def _validate_inbox_config(raw_val: Any) -> dict[str, Any]:
    if not isinstance(raw_val, dict):
        raise ValueError("inbox_config must be a JSON object.")
    raw_sub = str(raw_val.get("subdir") or "").strip().lower()
    if not PLUGIN_ID_RE.match(raw_sub):
        raise ValueError("inbox_config.subdir must match lowercase alphanumeric/hyphen (2-49 chars).")
    raw_exts = raw_val.get("allowed_extensions", [])
    if not isinstance(raw_exts, list) or not all(isinstance(e, str) for e in raw_exts):
        raise ValueError("inbox_config.allowed_extensions must be an array of strings.")
    norm_exts: list[str] = []
    for ext in raw_exts:
        cleaned = ext.strip().lower()
        if not cleaned:
            continue
        if not cleaned.startswith("."):
            cleaned = "." + cleaned
        if not re.match(r"^\.[a-z0-9]{1,16}$", cleaned):
            raise ValueError(f"Invalid extension: {ext}")
        if cleaned not in norm_exts:
            norm_exts.append(cleaned)
    return {
        "subdir": raw_sub,
        "allowed_extensions": norm_exts,
    }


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

    def _parse_manifest_dir(
        self,
        plugin_dir: Path,
        enabled_map: dict[str, bool],
        source: str = "bundled",
    ) -> dict[str, Any]:
        folder_id = plugin_dir.name
        manifest_path = plugin_dir / "manifest.json"
        resolved_dir = plugin_dir.resolve()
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
            "source": source,
            "removable": source == "user",
            "plugin_dir": str(resolved_dir),
            "entry": {},
            "inbox_config": None,
        }

        if not manifest_path.is_file():
            base["error"] = "Missing manifest.json file."
            return base

        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            base["error"] = f"Failed to parse manifest.json: {exc}"
            return base

        if not isinstance(raw, dict):
            base["error"] = "manifest.json root must be a JSON object."
            return base

        plugin_id = str(raw.get("id") or "").strip()
        if not PLUGIN_ID_RE.match(plugin_id):
            base["error"] = "id must match lowercase alphanumeric/hyphen (2-49 chars)."
            return base
        if plugin_id != folder_id:
            base["error"] = f"manifest id ('{plugin_id}') does not match folder name ('{folder_id}')."
            return base

        name = str(raw.get("name") or "").strip()
        version = str(raw.get("version") or "").strip()
        if not name or not version:
            base["error"] = "name and version are required strings."
            return base

        description = str(raw.get("description") or "").strip()
        permissions_raw = raw.get("permissions", [])
        if not isinstance(permissions_raw, list) or not all(isinstance(p, str) for p in permissions_raw):
            base["error"] = "permissions must be an array of strings."
            return base
        unknown_perms = [p for p in permissions_raw if p not in VALID_PERMISSIONS]
        if unknown_perms:
            base["error"] = f"Disallowed permissions: {', '.join(unknown_perms)}"
            return base

        contributes_raw = raw.get("contributes", {})
        if not isinstance(contributes_raw, dict):
            base["error"] = "contributes must be a JSON object."
            return base
        unknown_contribs = [k for k in contributes_raw.keys() if k not in VALID_CONTRIBUTES]
        if unknown_contribs:
            base["error"] = f"Disallowed contributes keys: {', '.join(unknown_contribs)}"
            return base

        entry_raw = raw.get("entry", {})
        if entry_raw is None:
            entry_raw = {}
        if not isinstance(entry_raw, dict):
            base["error"] = "entry must be a JSON object."
            return base
        unknown_entry = [k for k in entry_raw.keys() if k not in VALID_ENTRY_KEYS]
        if unknown_entry:
            base["error"] = f"Disallowed entry keys: {', '.join(unknown_entry)}"
            return base
        entry_clean: dict[str, str] = {}
        try:
            for k, v in entry_raw.items():
                entry_clean[k] = _validate_rel_entry(v, k)
        except ValueError as exc:
            base["error"] = str(exc)
            return base

        inbox_cfg_clean: dict[str, Any] | None = None
        if raw.get("inbox_config") is not None:
            try:
                inbox_cfg_clean = _validate_inbox_config(raw.get("inbox_config"))
            except ValueError as exc:
                base["error"] = str(exc)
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
            "source": source,
            "removable": source == "user",
            "plugin_dir": str(resolved_dir),
            "entry": entry_clean,
            "inbox_config": inbox_cfg_clean,
        }

    def list_plugins(self) -> list[dict[str, Any]]:
        enabled_map = self._read_state()
        by_id: dict[str, dict[str, Any]] = {}

        bundled_dir = config.PLUGINS_DIR.resolve()
        if bundled_dir.is_dir():
            for entry in sorted(bundled_dir.iterdir(), key=lambda p: p.name.lower()):
                if not entry.is_dir() or entry.name.startswith((".", "_")):
                    continue
                parsed = self._parse_manifest_dir(entry, enabled_map, source="bundled")
                by_id[parsed["id"]] = parsed

        user_dir = config.USER_PLUGINS_DIR.resolve()
        if user_dir.is_dir() and user_dir != bundled_dir:
            for entry in sorted(user_dir.iterdir(), key=lambda p: p.name.lower()):
                if not entry.is_dir() or entry.name.startswith((".", "_")):
                    continue
                parsed = self._parse_manifest_dir(entry, enabled_map, source="user")
                by_id[parsed["id"]] = parsed

        return sorted(by_id.values(), key=lambda p: str(p.get("id", "")).lower())

    def get_plugin(self, plugin_id: str) -> dict[str, Any]:
        for item in self.list_plugins():
            if item["id"] == plugin_id:
                return item
        raise FileNotFoundError(f"Plugin not found: {plugin_id}")

    def get_plugin_dir(self, plugin_id: str) -> Path:
        plugin = self.get_plugin(plugin_id)
        raw_dir = str(plugin.get("plugin_dir") or "").strip()
        if not raw_dir:
            raise FileNotFoundError(f"Plugin directory not found: {plugin_id}")
        return Path(raw_dir).resolve()

    def get_inbox_config(self, plugin_id: str) -> dict[str, Any] | None:
        try:
            plugin = self.get_plugin(plugin_id)
        except FileNotFoundError:
            return None
        if not plugin.get("valid"):
            return None
        cfg = plugin.get("inbox_config")
        return dict(cfg) if isinstance(cfg, dict) else None

    def _validate_zip_member(self, info: zipfile.ZipInfo) -> str:
        name = info.filename.replace("\\", "/")
        if not name or name.startswith("/") or "\x00" in name:
            raise ValueError(f"Disallowed archive path: {info.filename}")
        win_path = PureWindowsPath(info.filename)
        if win_path.is_absolute() or win_path.drive:
            raise ValueError(f"Absolute paths are not allowed in plugin archives: {info.filename}")
        parts = [p for p in name.split("/") if p]
        if any(p == ".." for p in parts):
            raise ValueError(f"Parent directory traversal (..) is not allowed: {info.filename}")
        mode = (info.external_attr >> 16) & 0o170000
        if mode == stat.S_IFLNK:
            raise ValueError(f"Symbolic links are not allowed in plugin archives: {info.filename}")
        return "/".join(parts)

    def _stage_plugin_zip(
        self,
        zip_path: Path,
        stage_root: Path,
    ) -> tuple[Path, dict[str, Any], str, list[str], list[str], int]:
        if not zip_path.is_file():
            raise FileNotFoundError("Plugin .zip file not found.")
        if not zipfile.is_zipfile(str(zip_path)):
            raise ValueError("Not a valid .zip archive.")

        digest = hashlib.sha256()
        with zip_path.open("rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                digest.update(chunk)
        sha256 = digest.hexdigest()

        bundled_ids = {
            str(p["id"])
            for p in self.list_plugins()
            if p.get("source") == "bundled"
        }

        total_bytes = 0
        entry_count = 0

        with zipfile.ZipFile(str(zip_path), "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_PLUGIN_ZIP_ENTRIES:
                raise ValueError(f"Archive entry count exceeds limit ({MAX_PLUGIN_ZIP_ENTRIES}).")
            for info in infos:
                entry_count += 1
                rel_clean = self._validate_zip_member(info)
                if not rel_clean:
                    continue
                total_bytes += max(0, int(info.file_size))
                if total_bytes > MAX_PLUGIN_ZIP_UNCOMPRESSED_BYTES:
                    raise ValueError("Archive uncompressed size exceeds limit (50MB).")

                target = (stage_root / rel_clean).resolve()
                try:
                    target.relative_to(stage_root)
                except ValueError as exc:
                    raise ValueError(f"Archive entry escapes staging directory: {info.filename}") from exc

                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    written = 0
                    with zf.open(info, "r") as src_f, target.open("wb") as dst_f:
                        while True:
                            chunk = src_f.read(65536)
                            if not chunk:
                                break
                            written += len(chunk)
                            if written > MAX_PLUGIN_ZIP_UNCOMPRESSED_BYTES:
                                raise ValueError("Archive uncompressed size exceeds limit (50MB).")
                            dst_f.write(chunk)

        if entry_count == 0:
            raise ValueError("Empty .zip archive.")

        # Locate manifest.json either at root or inside a single top-level directory.
        if (stage_root / "manifest.json").is_file():
            plugin_root = stage_root
            try:
                raw_manifest = json.loads((plugin_root / "manifest.json").read_text(encoding="utf-8"))
            except Exception as exc:
                raise ValueError(f"Failed to parse manifest.json: {exc}") from exc
            plugin_id = str(raw_manifest.get("id") or "").strip() if isinstance(raw_manifest, dict) else ""
            if not PLUGIN_ID_RE.match(plugin_id):
                raise ValueError("id must match lowercase alphanumeric/hyphen (2-49 chars).")
            wrapped = stage_root / f"__wrap_{plugin_id}" / plugin_id
            wrapped.mkdir(parents=True, exist_ok=True)
            for child in list(stage_root.iterdir()):
                if child.name == f"__wrap_{plugin_id}":
                    continue
                shutil.move(str(child), str(wrapped / child.name))
            plugin_root = wrapped
        else:
            top_dirs = [p for p in stage_root.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))]
            top_files = [p for p in stage_root.iterdir() if p.is_file() and not p.name.startswith(".")]
            if len(top_dirs) != 1 or top_files or not (top_dirs[0] / "manifest.json").is_file():
                raise ValueError("Archive must contain manifest.json at root or inside a single top-level folder.")
            plugin_root = top_dirs[0]

        parsed = self._parse_manifest_dir(plugin_root, {}, source="user")
        if not parsed["valid"]:
            raise ValueError(str(parsed["error"] or "Invalid plugin manifest."))
        plugin_id = str(parsed["id"])
        if plugin_id in bundled_ids:
            raise ValueError(f"Cannot overwrite bundled plugin '{plugin_id}' with an external plugin.")

        files: list[str] = []
        python_files: list[str] = []
        actual_bytes = 0
        resolved_plugin_root = plugin_root.resolve()
        for fp in sorted(resolved_plugin_root.rglob("*"), key=lambda p: p.as_posix().lower()):
            if not fp.is_file():
                continue
            rel_posix = fp.relative_to(resolved_plugin_root).as_posix()
            files.append(rel_posix)
            if fp.suffix.lower() == ".py":
                python_files.append(rel_posix)
            try:
                actual_bytes += fp.stat().st_size
            except OSError:
                pass

        return plugin_root, parsed, sha256, files, python_files, actual_bytes

    def inspect_plugin_zip(self, zip_path: Path) -> dict[str, Any]:
        """Dry-run inspect a plugin .zip without installing anything into USER_PLUGINS_DIR."""
        with tempfile.TemporaryDirectory(prefix="stratum_plugin_inspect_") as tmp_dir:
            stage_root = Path(tmp_dir).resolve()
            _plugin_root, parsed, sha256, files, python_files, total_bytes = self._stage_plugin_zip(
                zip_path, stage_root
            )
            entry = parsed.get("entry") if isinstance(parsed.get("entry"), dict) else {}
            user_dir = config.USER_PLUGINS_DIR.resolve()
            already_installed = (user_dir / str(parsed["id"])).exists()
            return {
                "ok": True,
                "sha256": sha256,
                "file_count": len(files),
                "total_bytes": total_bytes,
                "files": files,
                "python_files": python_files,
                "has_backend_code": bool(entry.get("backend") or entry.get("mcp") or python_files),
                "already_installed": already_installed,
                "plugin": {
                    "id": parsed["id"],
                    "name": parsed["name"],
                    "version": parsed["version"],
                    "description": parsed["description"],
                    "permissions": parsed["permissions"],
                    "contributes": parsed["contributes"],
                    "entry": entry,
                    "inbox_config": parsed["inbox_config"],
                    "default_enabled": parsed["default_enabled"],
                },
            }

    def install_plugin_from_zip(self, zip_path: Path) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="stratum_plugin_stage_") as tmp_dir:
            stage_root = Path(tmp_dir).resolve()
            plugin_root, parsed, _sha256, _files, _python_files, _total_bytes = self._stage_plugin_zip(
                zip_path, stage_root
            )
            plugin_id = str(parsed["id"])

            user_dir = config.USER_PLUGINS_DIR.resolve()
            user_dir.mkdir(parents=True, exist_ok=True)
            dest = (user_dir / plugin_id).resolve()
            try:
                dest.relative_to(user_dir)
            except ValueError as exc:
                raise ValueError("Invalid plugin installation path.") from exc

            backup: Path | None = None
            tmp_dest = user_dir / f".tmp_install_{plugin_id}"
            if tmp_dest.exists():
                shutil.rmtree(tmp_dest)
            shutil.copytree(plugin_root, tmp_dest)
            try:
                if dest.exists():
                    backup = user_dir / f".tmp_backup_{plugin_id}"
                    if backup.exists():
                        shutil.rmtree(backup)
                    os.replace(str(dest), str(backup))
                os.replace(str(tmp_dest), str(dest))
                if backup is not None and backup.exists():
                    shutil.rmtree(backup)
            except Exception:
                if tmp_dest.exists():
                    shutil.rmtree(tmp_dest)
                if backup is not None and backup.exists() and not dest.exists():
                    os.replace(str(backup), str(dest))
                raise

        return self.get_plugin(plugin_id)

    def uninstall_plugin(self, plugin_id: str) -> dict[str, Any]:
        plugin = self.get_plugin(plugin_id)
        if plugin.get("source") != "user":
            raise ValueError("Bundled plugins cannot be uninstalled.")
        user_dir = config.USER_PLUGINS_DIR.resolve()
        target = Path(str(plugin.get("plugin_dir") or "")).resolve()
        try:
            target.relative_to(user_dir)
        except ValueError as exc:
            raise ValueError("Invalid external plugin path.") from exc
        if target == user_dir:
            raise ValueError("Invalid external plugin path.")
        if target.exists():
            shutil.rmtree(target)

        enabled_map = self._read_state()
        if plugin_id in enabled_map:
            enabled_map.pop(plugin_id, None)
            self._write_state(enabled_map)
        return {"ok": True, "id": plugin_id}

    def set_enabled(self, plugin_id: str, enabled: bool) -> dict[str, Any]:
        plugin = self.get_plugin(plugin_id)
        if enabled and not plugin["valid"]:
            raise ValueError(f"Cannot enable invalid plugin: {plugin['error']}")
        enabled_map = self._read_state()
        enabled_map[plugin_id] = bool(enabled)
        self._write_state(enabled_map)
        return self.get_plugin(plugin_id)

    def require_permission(self, plugin_id: str, permission: str) -> dict[str, Any]:
        """Ensure plugin is valid, enabled, and declares the required manifest permission."""
        try:
            plugin = self.get_plugin(plugin_id)
        except FileNotFoundError as exc:
            raise ValueError(f"Plugin not found: {plugin_id}") from exc
        if not plugin.get("valid") or not plugin.get("enabled"):
            raise ValueError(f"Plugin '{plugin_id}' is disabled. Enable it in Settings.")
        perms = set(plugin.get("permissions") or [])
        if permission not in perms:
            raise PermissionError(f"Plugin '{plugin_id}' does not declare permission '{permission}'.")
        return plugin
