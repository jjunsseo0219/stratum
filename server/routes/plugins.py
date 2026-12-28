"""Plugin lifecycle, inspection, installation, and dynamic dispatch routes."""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route


def get_routes(srv: Any) -> list[Route]:
    config = srv.config

    async def api_plugins_list(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        plugins = await asyncio.to_thread(srv.plugin_loader.list_plugins)
        if getattr(request.state, "auth_scope", "") == "ui":
            payload: dict[str, Any] = {
                "plugins": plugins,
                "plugins_dir": str(config.PLUGINS_DIR),
                "user_plugins_dir": str(config.USER_PLUGINS_DIR),
            }
        else:
            payload = {
                "plugins": [
                    {k: v for k, v in p.items() if k not in ("manifest_path", "plugin_dir")}
                    for p in plugins
                ]
            }
        return JSONResponse(payload)

    async def _read_uploaded_plugin_zip(request: Request) -> Path:
        raw_len = request.headers.get("content-length")
        max_bytes = srv.MAX_PLUGIN_ZIP_BYTES
        if raw_len and raw_len.isdigit() and int(raw_len) > max_bytes + (1024 * 1024):
            raise OverflowError("Plugin archive too large (max 30MB)")
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise ValueError("file field is required")
        filename = str(getattr(upload, "filename", "") or "")
        if not filename.lower().endswith(".zip"):
            raise ValueError("Only .zip plugin archives are supported")

        fd, tmp_name = tempfile.mkstemp(prefix="stratum_plugin_upload_", suffix=".zip")
        tmp_path = Path(tmp_name)
        total = 0
        try:
            try:
                with os.fdopen(fd, "wb") as out_f:
                    while True:
                        chunk = await upload.read(65536)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > max_bytes:
                            raise OverflowError("Plugin archive too large (max 30MB)")
                        out_f.write(chunk)
            finally:
                try:
                    await upload.close()
                except Exception:
                    pass
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise
        return tmp_path

    async def api_plugin_inspect(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        tmp_path: Path | None = None
        try:
            tmp_path = await _read_uploaded_plugin_zip(request)
            res = await asyncio.to_thread(srv.plugin_loader.inspect_plugin_zip, tmp_path)
            return JSONResponse(res, status_code=200)
        except OverflowError as exc:
            return JSONResponse({"error": str(exc)}, status_code=413)
        except Exception as exc:
            return srv._err(exc, 400)
        finally:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    async def api_plugin_install(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        tmp_path: Path | None = None
        try:
            tmp_path = await _read_uploaded_plugin_zip(request)
            res = await asyncio.to_thread(srv.plugin_loader.install_plugin_from_zip, tmp_path)
            srv._reset_plugin_workers()
            return JSONResponse({"ok": True, "plugin": res}, status_code=201)
        except OverflowError as exc:
            return JSONResponse({"error": str(exc)}, status_code=413)
        except Exception as exc:
            return srv._err(exc, 400)
        finally:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    async def api_plugin_uninstall(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        plugin_id = request.path_params.get("plugin_id", "")
        try:
            res = await asyncio.to_thread(srv.plugin_loader.uninstall_plugin, plugin_id)
            srv._reset_plugin_workers()
            return JSONResponse(res)
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_plugin_toggle(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        plugin_id = request.path_params.get("plugin_id", "")
        try:
            body = await srv._json_body(request)
            if "enabled" not in body or not isinstance(body["enabled"], bool):
                return JSONResponse({"error": "enabled (boolean) is required"}, status_code=400)
            res = await asyncio.to_thread(srv.plugin_loader.set_enabled, plugin_id, body["enabled"])
            srv._reset_plugin_workers()
            return JSONResponse({"ok": True, "plugin": res})
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except Exception as exc:
            return srv._err(exc, 400)

    return [
        Route("/api/plugins", api_plugins_list),
        Route("/api/plugins/inspect", api_plugin_inspect, methods=["POST"]),
        Route("/api/plugins/install", api_plugin_install, methods=["POST"]),
        Route("/api/plugins/{plugin_id}/toggle", api_plugin_toggle, methods=["POST"]),
        Route("/api/plugins/{plugin_id}", api_plugin_uninstall, methods=["DELETE"]),
    ]


def get_catchall_routes(srv: Any) -> list[Route]:
    async def api_plugin_dispatch(request: Request) -> Response:
        return await srv.plugin_runtime.dispatch_request(request)

    return [
        Route("/api/{plugin_path:path}", api_plugin_dispatch, methods=["GET", "POST", "PATCH", "PUT", "DELETE"]),
    ]
