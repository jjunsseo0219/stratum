"""Vault health, status, file CRUD, recovery, timeline, and git routes."""

from __future__ import annotations

import asyncio
import mimetypes
from typing import Any

from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route


def get_routes(srv: Any) -> list[Route]:
    config = srv.config
    onboarding = srv.onboarding

    async def api_health(request: Request) -> Response:
        return JSONResponse({"status": "ok", "app": "stratum"})

    def _gather_status() -> dict[str, Any]:
        pending_count = len(srv.proposal_store.list_proposals("pending"))
        queued_inbox = len(srv.inbox_service.list_items("queued"))
        plugin_metrics = srv.plugin_runtime.collect_status_metrics()
        review_exams = int(plugin_metrics.get("review_exams", 0) or 0)
        review_handoffs = int(plugin_metrics.get("review_handoffs", 0) or 0)
        auto_cfg = srv.automation_service.get_config()
        auto_last = srv.automation_service.status(limit=1).get("last_run_at", "")
        sync_status = srv.rag_bridge.get_sync_status()
        return {
            "status": "ok",
            "app": "stratum",
            "vault_exists": config.VAULT_ROOT.exists(),
            "pending_proposals": pending_count,
            "queued_inbox": queued_inbox,
            "review_exams": review_exams,
            "review_handoffs": review_handoffs,
            "automation": {
                "enabled": bool(auto_cfg.get("enabled", True)),
                "worker_running": srv.automation_service.is_running(),
                "last_run_at": auto_last,
            },
            "watcher_mode": srv.vault_watcher.mode,
            "sync": sync_status,
        }

    async def api_status(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        payload = await asyncio.to_thread(_gather_status)
        if getattr(request.state, "auth_scope", "") == "ui":
            payload["vault_root"] = str(config.VAULT_ROOT)
        return JSONResponse(payload)

    async def api_mcp_snippet(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        return JSONResponse(onboarding.build_mcp_snippet())

    async def api_auth_ticket(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            scope = str(body.get("scope") or "").strip().lower()
            ticket = config.issue_scoped_ticket(scope, ttl_sec=900)
            return JSONResponse({"ok": True, "scope": scope, "ticket": ticket, "expires_in": 900})
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_config(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        data = await asyncio.to_thread(srv.vault_service.load_obsidian_config)
        if getattr(request.state, "auth_scope", "") != "ui":
            data = {k: v for k, v in data.items() if k != "vault_root"}
        return JSONResponse(data)

    async def api_vault_tree(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        include_past = request.query_params.get("include_past", "0") in ("1", "true", "yes")
        data = await asyncio.to_thread(srv.vault_service.list_vault_tree, include_past)
        if getattr(request.state, "auth_scope", "") != "ui":
            data = {k: v for k, v in data.items() if k != "vault_root"}
        return JSONResponse(data)

    async def api_note_read(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        rel = request.query_params.get("path", "")
        is_preview = request.query_params.get("preview", "0") in ("1", "true", "yes")
        try:
            data = await asyncio.to_thread(srv.vault_service.read_note, rel)
            if not is_preview:
                try:
                    boosted = await asyncio.to_thread(
                        srv.rag_bridge.search_index.hebbian.record_note_access,
                        data["path"],
                    )
                    if boosted:
                        srv.graph_bridge.invalidate()
                except Exception:
                    pass
            return JSONResponse(data)
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_note_save(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            rel = str(body.get("path") or "")
            content = str(body.get("content") if body.get("content") is not None else "")
            record_recovery = bool(body.get("record_recovery", True))
            res = await asyncio.to_thread(srv.vault_service.save_note, rel, content, record_recovery)
            if "mtime_ns" in res:
                srv.vault_watcher.mark_internal_mtime(res["path"], res["mtime_ns"])
            if res.get("graph_dirty", True):
                srv.graph_bridge.invalidate()
            await asyncio.to_thread(srv.rag_bridge.schedule_incremental_sync, res["path"])
            return JSONResponse(res)
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_note_create(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            rel = str(body.get("path") or "")
            content = str(body.get("content") or "")
            res = await asyncio.to_thread(srv.vault_service.create_note, rel, content)
            if "mtime_ns" in res:
                srv.vault_watcher.mark_internal_mtime(res["path"], res["mtime_ns"])
            srv.graph_bridge.invalidate()
            await asyncio.to_thread(srv.rag_bridge.schedule_incremental_sync, res["path"])
            srv.vault_watcher.broadcast("vault_changed", {"added": [res["path"]], "removed": [], "modified": []})
            return JSONResponse(res)
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except FileExistsError as exc:
            return srv._err(exc, 409)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_folder_create(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            rel = str(body.get("path") or "")
            res = await asyncio.to_thread(srv.vault_service.create_folder, rel)
            srv.vault_watcher.broadcast("vault_changed", {"added": [res["path"]], "removed": [], "modified": []})
            return JSONResponse(res)
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_entry_rename(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            old_rel = str(body.get("old_path") or "")
            new_rel = str(body.get("new_path") or "")
            update_links = bool(body.get("update_links", True))
            res = await asyncio.to_thread(srv.vault_service.rename_entry, old_rel, new_rel, update_links)
            srv.graph_bridge.invalidate()
            await asyncio.to_thread(srv.rag_bridge.schedule_incremental_sync, res["new_path"])
            for u in res.get("updated_links_files", []):
                await asyncio.to_thread(srv.rag_bridge.schedule_incremental_sync, u)
            srv.vault_watcher.broadcast(
                "vault_changed",
                {"added": [res["new_path"]], "removed": [res["old_path"]], "modified": res.get("updated_links_files", [])},
            )
            return JSONResponse(res)
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except FileExistsError as exc:
            return srv._err(exc, 409)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_entry_delete(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            rel = str(body.get("path") or "")
            res = await asyncio.to_thread(srv.vault_service.delete_entry, rel)
            srv.graph_bridge.invalidate()
            srv.vault_watcher.broadcast("vault_changed", {"added": [], "removed": [res["deleted_path"]], "modified": []})
            return JSONResponse(res)
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_note_archive(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            rel = str(body.get("path") or "")
            reason = str(body.get("reason") or "")
            mode = str(body.get("mode") or "snapshot")
            if mode not in ("snapshot", "move"):
                mode = "snapshot"
            res = await asyncio.to_thread(srv.vault_service.archive_to_past, rel, reason, mode)
            if mode == "move":
                srv.graph_bridge.invalidate()
                srv.vault_watcher.broadcast("vault_changed", {"added": [], "removed": [rel], "modified": []})
            return JSONResponse(res)
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_file_raw(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False, ticket_scope="raw")) is not None:
            return denied
        rel = request.query_params.get("path", "")
        try:
            abs_path = config.resolve_vault_path(
                rel,
                must_exist=True,
                allowed_extensions=set(config.SUPPORTED_EXTENSIONS.keys()),
            )
            if not abs_path.is_file():
                return JSONResponse({"error": "Not a file"}, status_code=400)
            ext = abs_path.suffix.lower()
            mime, _ = mimetypes.guess_type(str(abs_path))
            if ext == ".pdf":
                mime = "application/pdf"
            elif ext == ".svg":
                mime = "image/svg+xml"
            headers = {
                "Accept-Ranges": "bytes",
                "Cache-Control": "no-cache",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            }
            if ext == ".svg":
                headers["Content-Security-Policy"] = (
                    "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox"
                )
            return FileResponse(
                str(abs_path),
                media_type=mime or "application/octet-stream",
                headers=headers,
            )
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_recovery_list(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        rel = request.query_params.get("path", "")
        items = await asyncio.to_thread(srv.vault_service.list_recovery_snapshots, rel)
        return JSONResponse({"snapshots": items})

    async def api_recovery_read(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        snap_id = request.query_params.get("id", "")
        try:
            return JSONResponse(await asyncio.to_thread(srv.vault_service.read_recovery_snapshot, snap_id))
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_recovery_restore(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            rel = str(body.get("path") or "")
            snap_id = str(body.get("id") or "")
            res = await asyncio.to_thread(srv.vault_service.restore_recovery_snapshot, rel, snap_id)
            srv.graph_bridge.invalidate()
            return JSONResponse(res)
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_note_timeline(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        rel = request.query_params.get("path", "")
        try:
            return JSONResponse(await asyncio.to_thread(srv.vault_service.get_note_timeline, rel))
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_note_timeline_diff(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        rel = request.query_params.get("path", "")
        source = request.query_params.get("source", "")
        ref = request.query_params.get("ref", "")
        try:
            return JSONResponse(await asyncio.to_thread(srv.vault_service.get_note_timeline_diff, rel, source, ref))
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_git_status(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        return JSONResponse(await asyncio.to_thread(srv.vault_service.git_status))

    async def api_git_commit(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            msg = str(body.get("message") or "")
            res = await asyncio.to_thread(srv.vault_service.git_commit, msg)
            if res.get("ok"):
                srv.graph_bridge.invalidate()
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except Exception as exc:
            return srv._err(exc, 400)

    return [
        Route("/api/health", api_health),
        Route("/api/status", api_status, methods=["GET"]),
        Route("/api/mcp/snippet", api_mcp_snippet, methods=["GET"]),
        Route("/api/auth/ticket", api_auth_ticket, methods=["POST"]),
        Route("/api/config", api_config),
        Route("/api/vault/tree", api_vault_tree),
        Route("/api/notes/read", api_note_read),
        Route("/api/notes/save", api_note_save, methods=["POST"]),
        Route("/api/notes/create", api_note_create, methods=["POST"]),
        Route("/api/folders/create", api_folder_create, methods=["POST"]),
        Route("/api/entries/rename", api_entry_rename, methods=["POST"]),
        Route("/api/entries/delete", api_entry_delete, methods=["POST"]),
        Route("/api/notes/archive", api_note_archive, methods=["POST"]),
        Route("/api/files/raw", api_file_raw),
        Route("/api/recovery/list", api_recovery_list),
        Route("/api/recovery/read", api_recovery_read),
        Route("/api/recovery/restore", api_recovery_restore, methods=["POST"]),
        Route("/api/notes/timeline", api_note_timeline),
        Route("/api/notes/timeline/diff", api_note_timeline_diff),
        Route("/api/git/status", api_git_status),
        Route("/api/git/commit", api_git_commit, methods=["POST"]),
    ]
