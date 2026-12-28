"""AI edit proposals, UI open-note dispatch, and inbox routes."""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from ..proposals import ConflictError


def get_routes(srv: Any) -> list[Route]:
    config = srv.config

    async def api_proposals_list(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        status = request.query_params.get("status", "pending")
        items = await asyncio.to_thread(srv.proposal_store.list_proposals, status)
        pending_count = (
            len(items)
            if status.lower() == "pending"
            else await asyncio.to_thread(lambda: len(srv.proposal_store.list_proposals("pending")))
        )
        return JSONResponse({"proposals": items, "pending_count": pending_count})

    async def api_proposal_get(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        proposal_id = request.path_params.get("proposal_id", "")
        try:
            return JSONResponse(await asyncio.to_thread(srv.proposal_store.get_proposal, proposal_id))
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_proposal_create(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            rel = str(body.get("path") or "")
            content = str(body.get("content") if body.get("content") is not None else "")
            reason = str(body.get("reason") or "")
            source = str(body.get("source") or "mcp")
            require_review = bool(body.get("require_review", False))
            record = await asyncio.to_thread(
                srv.proposal_store.create_proposal, rel, content, reason, source, require_review
            )
            eval_res = await asyncio.to_thread(srv.automation_service.evaluate_proposal, record["id"])
            summary = eval_res["proposal"]
            if not eval_res["auto_approved"]:
                srv.vault_watcher.broadcast("proposal_created", summary)
            return JSONResponse(
                {"ok": True, "auto_approved": bool(eval_res["auto_approved"]), "proposal": summary},
                status_code=201,
            )
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_proposal_accept(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        proposal_id = request.path_params.get("proposal_id", "")
        try:
            body = await srv._json_body(request)
            force = bool(body.get("force", False))
            note = str(body.get("note") or "")
            raw_final = body.get("final_content")
            final_content = None if raw_final is None else str(raw_final)
            # Always attribute UI acceptance to "user" server-side (prevent spoofing).
            res = await asyncio.to_thread(
                srv.proposal_store.accept_proposal,
                proposal_id,
                force,
                False,
                "",
                "user",
                note,
                final_content,
            )
            summary = res["proposal"]
            rel = summary["path"]
            save_res = res.get("save") or {}
            if "mtime_ns" in save_res:
                srv.vault_watcher.mark_internal_mtime(rel, save_res["mtime_ns"])
            srv.graph_bridge.invalidate()
            await asyncio.to_thread(srv.rag_bridge.schedule_incremental_sync, rel)
            srv.vault_watcher.broadcast("proposal_updated", summary)
            srv.vault_watcher.broadcast("vault_changed", {"added": [], "removed": [], "modified": [rel]})
            return JSONResponse({"ok": True, **res})
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except ConflictError as exc:
            return srv._err(exc, 409)
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_proposal_reject(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        proposal_id = request.path_params.get("proposal_id", "")
        try:
            body = await srv._json_body(request)
            note = str(body.get("note") or "")
            res = await asyncio.to_thread(srv.proposal_store.reject_proposal, proposal_id, note)
            srv.vault_watcher.broadcast("proposal_updated", res["proposal"])
            return JSONResponse({"ok": True, **res})
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_proposal_batch(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            action = str(body.get("action") or "").strip().lower()
            if action not in ("accept", "reject"):
                return JSONResponse({"error": "action must be 'accept' or 'reject'"}, status_code=400)
            raw_ids = body.get("ids")
            if not isinstance(raw_ids, list) or not raw_ids:
                return JSONResponse({"error": "Proposal ids list must not be empty"}, status_code=400)
            note = str(body.get("note") or "")
            succeeded: list[str] = []
            conflicts: list[str] = []
            errors: list[dict[str, str]] = []
            modified_paths: list[str] = []

            for raw_id in raw_ids[:100]:
                pid = str(raw_id or "").strip()
                if not pid:
                    continue
                try:
                    if action == "accept":
                        res = await asyncio.to_thread(
                            srv.proposal_store.accept_proposal,
                            pid,
                            False,
                            False,
                            "",
                            "user",
                            note,
                            None,
                        )
                        summary = res["proposal"]
                        save_res = res.get("save") or {}
                        if "mtime_ns" in save_res:
                            srv.vault_watcher.mark_internal_mtime(summary["path"], save_res["mtime_ns"])
                        modified_paths.append(summary["path"])
                        await asyncio.to_thread(srv.rag_bridge.schedule_incremental_sync, summary["path"])
                        srv.vault_watcher.broadcast("proposal_updated", summary)
                    else:
                        res = await asyncio.to_thread(srv.proposal_store.reject_proposal, pid, note)
                        srv.vault_watcher.broadcast("proposal_updated", res["proposal"])
                    succeeded.append(pid)
                except ConflictError:
                    conflicts.append(pid)
                except Exception as exc:
                    errors.append({"id": pid, "error": srv._sanitize_error_text(str(exc))})

            if modified_paths:
                srv.graph_bridge.invalidate()
                srv.vault_watcher.broadcast(
                    "vault_changed",
                    {"added": [], "removed": [], "modified": list(dict.fromkeys(modified_paths))},
                )
            return JSONResponse(
                {
                    "ok": True,
                    "action": action,
                    "succeeded": succeeded,
                    "conflicts": conflicts,
                    "errors": errors,
                }
            )
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_ui_open_note(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            rel_in = str(body.get("path") or "")
            abs_path = config.resolve_vault_path(
                rel_in,
                must_exist=True,
                allowed_extensions=set(config.SUPPORTED_EXTENSIONS.keys()),
            )
            if not abs_path.is_file():
                return JSONResponse({"error": "Not a file"}, status_code=400)
            rel = config.to_rel_posix(abs_path)
            line_raw = body.get("line")
            line = int(line_raw) if line_raw is not None and str(line_raw).strip() != "" else None
            split_raw = body.get("split")
            split = split_raw if split_raw in ("row", "column") else None
            payload = {"path": rel, "line": line, "split": split}
            srv.vault_watcher.broadcast("open_note_requested", payload)
            return JSONResponse({"ok": True, **payload})
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_inbox_items(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        status = request.query_params.get("status", "all")
        plugin_id = request.query_params.get("plugin_id", "")
        items = await asyncio.to_thread(srv.inbox_service.list_items, status, plugin_id)
        queued_count = (
            len(items)
            if status.lower() == "queued" and not plugin_id
            else await asyncio.to_thread(lambda: len(srv.inbox_service.list_items("queued")))
        )
        if getattr(request.state, "auth_scope", "") == "ui":
            payload: dict[str, Any] = {
                "items": items,
                "queued_count": queued_count,
                "inbox_dir": str(config.INBOX_DIR),
            }
        else:
            payload = {
                "items": [
                    {k: v for k, v in it.items() if k not in ("original_path", "inbox_path")}
                    for it in items
                ],
                "queued_count": queued_count,
            }
        return JSONResponse(payload)

    async def api_inbox_submit(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            file_path = str(body.get("file_path") or "")
            plugin_id = str(body.get("plugin_id") or "general")
            copy_to_inbox = bool(body.get("copy_to_inbox", True))
            res = await asyncio.to_thread(srv.inbox_service.submit_file, file_path, plugin_id, copy_to_inbox)
            if not res["duplicate"]:
                srv.vault_watcher.broadcast("inbox_submitted", res["item"])
            return JSONResponse(res, status_code=200 if res["duplicate"] else 201)
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_inbox_upload(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        raw_len = request.headers.get("content-length")
        if raw_len and raw_len.isdigit() and int(raw_len) > srv.MAX_UPLOAD_BYTES + (1024 * 1024):
            return JSONResponse({"error": "File too large (max 50MB)"}, status_code=413)
        tmp_path: Path | None = None
        try:
            form = await request.form()
            upload = form.get("file")
            plugin_id = str(form.get("plugin_id") or "general").strip() or "general"
            if upload is None or not hasattr(upload, "read"):
                return JSONResponse({"error": "file field is required"}, status_code=400)
            filename = str(getattr(upload, "filename", "") or "")
            if not filename:
                return JSONResponse({"error": "filename is required"}, status_code=400)

            fd, tmp_name = tempfile.mkstemp(prefix="stratum_upload_")
            tmp_path = Path(tmp_name)
            total = 0
            try:
                with os.fdopen(fd, "wb") as out_f:
                    while True:
                        chunk = await upload.read(65536)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > srv.MAX_UPLOAD_BYTES:
                            raise OverflowError("File too large (max 50MB)")
                        out_f.write(chunk)
            finally:
                try:
                    await upload.close()
                except Exception:
                    pass

            res = await asyncio.to_thread(srv.inbox_service.stage_uploaded_file, filename, tmp_path, plugin_id)
            if not res["duplicate"]:
                srv.vault_watcher.broadcast("inbox_submitted", res["item"])
            return JSONResponse(res, status_code=200 if res["duplicate"] else 201)
        except OverflowError as exc:
            return JSONResponse({"error": str(exc)}, status_code=413)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)
        finally:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    return [
        Route("/api/proposals", api_proposals_list, methods=["GET"]),
        Route("/api/proposals", api_proposal_create, methods=["POST"]),
        Route("/api/proposals/batch", api_proposal_batch, methods=["POST"]),
        Route("/api/proposals/{proposal_id}", api_proposal_get),
        Route("/api/proposals/{proposal_id}/accept", api_proposal_accept, methods=["POST"]),
        Route("/api/proposals/{proposal_id}/reject", api_proposal_reject, methods=["POST"]),
        Route("/api/ui/open-note", api_ui_open_note, methods=["POST"]),
        Route("/api/inbox/items", api_inbox_items, methods=["GET"]),
        Route("/api/inbox/submit", api_inbox_submit, methods=["POST"]),
        Route("/api/inbox/upload", api_inbox_upload, methods=["POST"]),
    ]
