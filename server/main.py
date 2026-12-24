"""Starlette ASGI bridge server for Stratum."""

from __future__ import annotations

import asyncio
import json
import mimetypes
from contextlib import asynccontextmanager
from typing import Any

from sse_starlette.sse import EventSourceResponse
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from . import config
from .automation_service import AutomationService
from .chat_service import ChatService
from .chronicle_service import ChronicleService
from .exam_service import ExamService
from .graph_bridge import GraphBridge
from .handoff_service import HandoffService
from .inbox_service import InboxService
from .office_service import OfficeService
from .plugin_loader import PluginLoader
from .proposals import ConflictError, ProposalStore
from .rag_bridge import RagBridge
from .vault_service import VaultService, VaultWatcher

vault_service = VaultService()
rag_bridge = RagBridge(vault_service)
graph_bridge = GraphBridge(vault_service)
plugin_loader = PluginLoader()
proposal_store = ProposalStore(vault_service)
inbox_service = InboxService()
chat_service = ChatService(rag_bridge, plugin_loader)
exam_service = ExamService(vault_service, rag_bridge, inbox_service, plugin_loader, chat_service)
handoff_service = HandoffService(plugin_loader)
office_service = OfficeService(vault_service, inbox_service, plugin_loader)
vault_watcher = VaultWatcher(vault_service, interval=1.5)
chronicle_service = ChronicleService(vault_service, graph_bridge)
automation_service = AutomationService(
    vault_service=vault_service,
    rag_bridge=rag_bridge,
    graph_bridge=graph_bridge,
    plugin_loader=plugin_loader,
    proposal_store=proposal_store,
    inbox_service=inbox_service,
    exam_service=exam_service,
    office_service=office_service,
    vault_watcher=vault_watcher,
)


def _check_auth(request: Request) -> JSONResponse | None:
    if not config.AUTH_TOKEN:
        return None
    if request.url.path == "/api/health":
        return None
    tok = request.headers.get("X-Stratum-Token") or request.query_params.get("token")
    if tok != config.AUTH_TOKEN:
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    return None


def _err(exc: Exception, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=status)


async def _json_body(request: Request) -> dict[str, Any]:
    data = await request.json()
    return data if isinstance(data, dict) else {}


async def api_health(request: Request) -> Response:
    pending_count = await asyncio.to_thread(lambda: len(proposal_store.list_proposals("pending")))
    queued_inbox = await asyncio.to_thread(lambda: len(inbox_service.list_items("queued")))
    review_exams = await asyncio.to_thread(
        lambda: len(inbox_service.list_items("review_needed", "exam-analyzer"))
    )
    review_handoffs = await asyncio.to_thread(handoff_service.count_review_needed)
    auto_status = await asyncio.to_thread(lambda: automation_service.get_config())
    return JSONResponse({
        "status": "ok",
        "app": "stratum",
        "vault_root": str(config.VAULT_ROOT),
        "vault_exists": config.VAULT_ROOT.exists(),
        "pending_proposals": pending_count,
        "queued_inbox": queued_inbox,
        "review_exams": review_exams,
        "review_handoffs": review_handoffs,
        "automation": {
            "enabled": bool(auto_status.get("enabled", True)),
            "worker_running": automation_service.is_running(),
            "last_run_at": automation_service.status(limit=1).get("last_run_at", ""),
        },
        "sync": rag_bridge.get_sync_status(),
    })


async def api_config(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    return JSONResponse(vault_service.load_obsidian_config())


async def api_vault_tree(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    include_past = request.query_params.get("include_past", "0") in ("1", "true", "yes")
    data = await asyncio.to_thread(vault_service.list_vault_tree, include_past)
    return JSONResponse(data)


async def api_note_read(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    rel = request.query_params.get("path", "")
    try:
        data = await asyncio.to_thread(vault_service.read_note, rel)
        return JSONResponse(data)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_note_save(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel = str(body.get("path") or "")
        content = str(body.get("content") if body.get("content") is not None else "")
        record_recovery = bool(body.get("record_recovery", True))
        res = await asyncio.to_thread(vault_service.save_note, rel, content, record_recovery)
        graph_bridge.invalidate()
        rag_bridge.schedule_incremental_sync(res["path"])
        return JSONResponse(res)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_note_create(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel = str(body.get("path") or "")
        content = str(body.get("content") or "")
        res = await asyncio.to_thread(vault_service.create_note, rel, content)
        graph_bridge.invalidate()
        rag_bridge.schedule_incremental_sync(res["path"])
        vault_watcher.broadcast("vault_changed", {"added": [res["path"]], "removed": [], "modified": []})
        return JSONResponse(res)
    except FileExistsError as exc:
        return _err(exc, 409)
    except Exception as exc:
        return _err(exc, 400)


async def api_folder_create(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel = str(body.get("path") or "")
        res = await asyncio.to_thread(vault_service.create_folder, rel)
        vault_watcher.broadcast("vault_changed", {"added": [res["path"]], "removed": [], "modified": []})
        return JSONResponse(res)
    except Exception as exc:
        return _err(exc, 400)


async def api_entry_rename(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        old_rel = str(body.get("old_path") or "")
        new_rel = str(body.get("new_path") or "")
        update_links = bool(body.get("update_links", True))
        res = await asyncio.to_thread(vault_service.rename_entry, old_rel, new_rel, update_links)
        graph_bridge.invalidate()
        rag_bridge.schedule_incremental_sync(res["new_path"])
        for u in res.get("updated_links_files", []):
            rag_bridge.schedule_incremental_sync(u)
        vault_watcher.broadcast(
            "vault_changed",
            {"added": [res["new_path"]], "removed": [res["old_path"]], "modified": res.get("updated_links_files", [])},
        )
        return JSONResponse(res)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except FileExistsError as exc:
        return _err(exc, 409)
    except Exception as exc:
        return _err(exc, 400)


async def api_note_archive(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel = str(body.get("path") or "")
        reason = str(body.get("reason") or "")
        mode = str(body.get("mode") or "snapshot")
        if mode not in ("snapshot", "move"):
            mode = "snapshot"
        res = await asyncio.to_thread(vault_service.archive_to_past, rel, reason, mode)
        if mode == "move":
            graph_bridge.invalidate()
            vault_watcher.broadcast("vault_changed", {"added": [], "removed": [rel], "modified": []})
        return JSONResponse(res)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_file_raw(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    rel = request.query_params.get("path", "")
    try:
        abs_path = config.resolve_vault_path(rel, must_exist=True)
        if not abs_path.is_file():
            return JSONResponse({"error": "Not a file"}, status_code=400)
        if config.is_sensitive_name(abs_path.name):
            return JSONResponse({"error": "Forbidden"}, status_code=403)
        mime, _ = mimetypes.guess_type(str(abs_path))
        if abs_path.suffix.lower() == ".pdf":
            mime = "application/pdf"
        return FileResponse(
            str(abs_path),
            media_type=mime or "application/octet-stream",
            headers={"Accept-Ranges": "bytes", "Cache-Control": "no-cache"},
        )
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_search(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    q = request.query_params.get("q", "")
    mode = request.query_params.get("mode", "hybrid")
    category = request.query_params.get("category", "")
    top_k = int(request.query_params.get("top_k", "20") or 20)
    use_graph = request.query_params.get("use_graph", "1") in ("1", "true", "yes")
    include_past = request.query_params.get("include_past", "0") in ("1", "true", "yes")
    data = await asyncio.to_thread(
        rag_bridge.search_notes, q, mode, category, top_k, use_graph, include_past
    )
    return JSONResponse(data)


async def api_related(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    rel = request.query_params.get("path", "")
    top_k = int(request.query_params.get("top_k", "8") or 8)
    try:
        data = await asyncio.to_thread(rag_bridge.get_related_notes, rel, top_k)
        return JSONResponse(data)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_suggest_links(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel = str(body.get("path") or "")
        text = str(body.get("text") or "")
        top_k = int(body.get("top_k", 6) or 6)
        data = await asyncio.to_thread(rag_bridge.suggest_wikilinks, rel, text, top_k)
        return JSONResponse(data)
    except Exception as exc:
        return _err(exc, 400)


async def api_lint(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    data = await asyncio.to_thread(rag_bridge.run_vault_lint)
    return JSONResponse(data)


async def api_tags(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    return JSONResponse({"tags": await asyncio.to_thread(vault_service.get_all_tags)})


async def api_properties(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    return JSONResponse({"properties": await asyncio.to_thread(vault_service.get_all_properties)})


async def api_graph_3d(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    rebuild = request.query_params.get("rebuild", "0") in ("1", "true", "yes")
    data = await asyncio.to_thread(graph_bridge.build_3d_graph, rebuild)
    return JSONResponse(data)


async def api_graph_local(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    rel = request.query_params.get("path", "")
    depth = int(request.query_params.get("depth", "2") or 2)
    data = await asyncio.to_thread(graph_bridge.get_local_graph, rel, depth)
    return JSONResponse(data)


async def api_recovery_list(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    rel = request.query_params.get("path", "")
    items = await asyncio.to_thread(vault_service.list_recovery_snapshots, rel)
    return JSONResponse({"snapshots": items})


async def api_recovery_read(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    snap_id = request.query_params.get("id", "")
    try:
        return JSONResponse(await asyncio.to_thread(vault_service.read_recovery_snapshot, snap_id))
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_recovery_restore(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel = str(body.get("path") or "")
        snap_id = str(body.get("id") or "")
        res = await asyncio.to_thread(vault_service.restore_recovery_snapshot, rel, snap_id)
        graph_bridge.invalidate()
        return JSONResponse(res)
    except Exception as exc:
        return _err(exc, 400)


async def api_note_timeline(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    rel = request.query_params.get("path", "")
    try:
        return JSONResponse(await asyncio.to_thread(vault_service.get_note_timeline, rel))
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_note_timeline_diff(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    rel = request.query_params.get("path", "")
    source = request.query_params.get("source", "")
    ref = request.query_params.get("ref", "")
    try:
        return JSONResponse(await asyncio.to_thread(vault_service.get_note_timeline_diff, rel, source, ref))
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_git_status(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    return JSONResponse(await asyncio.to_thread(vault_service.git_status))


async def api_git_commit(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        msg = str(body.get("message") or "")
        res = await asyncio.to_thread(vault_service.git_commit, msg)
        if res.get("ok"):
            graph_bridge.invalidate()
        return JSONResponse(res, status_code=200 if res.get("ok") else 400)
    except Exception as exc:
        return _err(exc, 400)


async def api_plugins_list(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    plugins = await asyncio.to_thread(plugin_loader.list_plugins)
    return JSONResponse({"plugins": plugins, "plugins_dir": str(config.PLUGINS_DIR)})


async def api_plugin_toggle(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    plugin_id = request.path_params.get("plugin_id", "")
    try:
        body = await _json_body(request)
        if "enabled" not in body or not isinstance(body["enabled"], bool):
            return JSONResponse({"error": "enabled (boolean) is required"}, status_code=400)
        res = await asyncio.to_thread(plugin_loader.set_enabled, plugin_id, body["enabled"])
        return JSONResponse({"ok": True, "plugin": res})
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_proposals_list(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    status = request.query_params.get("status", "pending")
    items = await asyncio.to_thread(proposal_store.list_proposals, status)
    pending_count = (
        len(items)
        if status.lower() == "pending"
        else await asyncio.to_thread(lambda: len(proposal_store.list_proposals("pending")))
    )
    return JSONResponse({"proposals": items, "pending_count": pending_count})


async def api_proposal_get(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    proposal_id = request.path_params.get("proposal_id", "")
    try:
        return JSONResponse(await asyncio.to_thread(proposal_store.get_proposal, proposal_id))
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_proposal_create(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel = str(body.get("path") or "")
        content = str(body.get("content") if body.get("content") is not None else "")
        reason = str(body.get("reason") or "")
        source = str(body.get("source") or "mcp")
        require_review = bool(body.get("require_review", False))
        record = await asyncio.to_thread(
            proposal_store.create_proposal, rel, content, reason, source, require_review
        )
        eval_res = await asyncio.to_thread(automation_service.evaluate_proposal, record["id"])
        summary = eval_res["proposal"]
        if not eval_res["auto_approved"]:
            vault_watcher.broadcast("proposal_created", summary)
        return JSONResponse(
            {"ok": True, "auto_approved": bool(eval_res["auto_approved"]), "proposal": summary},
            status_code=201,
        )
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_proposal_accept(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    proposal_id = request.path_params.get("proposal_id", "")
    try:
        body = await _json_body(request) if request.headers.get("content-length") not in (None, "0") else {}
        force = bool(body.get("force", False))
        note = str(body.get("note") or "")
        decided_by = str(body.get("decided_by") or "user")
        raw_final = body.get("final_content")
        final_content = None if raw_final is None else str(raw_final)
        res = await asyncio.to_thread(
            proposal_store.accept_proposal,
            proposal_id,
            force,
            False,
            "",
            decided_by,
            note,
            final_content,
        )
        summary = res["proposal"]
        rel = summary["path"]
        graph_bridge.invalidate()
        rag_bridge.schedule_incremental_sync(rel)
        vault_watcher.broadcast("proposal_updated", summary)
        vault_watcher.broadcast("vault_changed", {"added": [], "removed": [], "modified": [rel]})
        return JSONResponse({"ok": True, **res})
    except ConflictError as exc:
        return _err(exc, 409)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_proposal_reject(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    proposal_id = request.path_params.get("proposal_id", "")
    try:
        body = await _json_body(request) if request.headers.get("content-length") not in (None, "0") else {}
        note = str(body.get("note") or "")
        res = await asyncio.to_thread(proposal_store.reject_proposal, proposal_id, note)
        vault_watcher.broadcast("proposal_updated", res["proposal"])
        return JSONResponse({"ok": True, **res})
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_ui_open_note(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel_in = str(body.get("path") or "")
        abs_path = config.resolve_vault_path(rel_in, must_exist=True)
        if not abs_path.is_file():
            return JSONResponse({"error": "Not a file"}, status_code=400)
        if config.is_sensitive_name(abs_path.name):
            return JSONResponse({"error": "Forbidden"}, status_code=403)
        rel = config.to_rel_posix(abs_path)
        line_raw = body.get("line")
        line = int(line_raw) if line_raw is not None and str(line_raw).strip() != "" else None
        split_raw = body.get("split")
        split = split_raw if split_raw in ("row", "column") else None
        payload = {"path": rel, "line": line, "split": split}
        vault_watcher.broadcast("open_note_requested", payload)
        return JSONResponse({"ok": True, **payload})
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_inbox_items(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    status = request.query_params.get("status", "all")
    plugin_id = request.query_params.get("plugin_id", "")
    items = await asyncio.to_thread(inbox_service.list_items, status, plugin_id)
    queued_count = (
        len(items)
        if status.lower() == "queued" and not plugin_id
        else await asyncio.to_thread(lambda: len(inbox_service.list_items("queued")))
    )
    return JSONResponse({
        "items": items,
        "queued_count": queued_count,
        "inbox_dir": str(config.INBOX_DIR),
    })


async def api_inbox_submit(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        file_path = str(body.get("file_path") or "")
        plugin_id = str(body.get("plugin_id") or "exam-analyzer")
        copy_to_inbox = bool(body.get("copy_to_inbox", True))
        res = await asyncio.to_thread(inbox_service.submit_file, file_path, plugin_id, copy_to_inbox)
        if not res["duplicate"]:
            vault_watcher.broadcast("inbox_submitted", res["item"])
        return JSONResponse(res, status_code=200 if res["duplicate"] else 201)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_chat_health(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    return JSONResponse(await asyncio.to_thread(chat_service.health))


async def api_chat_config(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        cli_command = str(body.get("cli_command") or "")
        raw_args = body.get("extra_args")
        extra_args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
        model = str(body.get("model") or "")
        res = await asyncio.to_thread(chat_service.update_config, cli_command, extra_args, model)
        return JSONResponse({"ok": True, **res})
    except Exception as exc:
        return _err(exc, 400)


async def api_chat_sessions(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    sessions = await asyncio.to_thread(chat_service.list_sessions)
    return JSONResponse({"sessions": sessions})


async def api_chat_session_get(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    sid = request.path_params.get("session_id", "")
    try:
        msgs = await asyncio.to_thread(chat_service.get_session_messages, sid)
        return JSONResponse({"id": sid, "messages": msgs})
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_chat_session_delete(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    sid = request.path_params.get("session_id", "")
    try:
        return JSONResponse(await asyncio.to_thread(chat_service.delete_session, sid))
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_chat_abort(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        sid = str(body.get("session_id") or "")
        return JSONResponse(chat_service.abort(sid))
    except Exception as exc:
        return _err(exc, 400)


async def api_chat_stream(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
    except Exception as exc:
        return _err(exc, 400)
    session_id = str(body.get("session_id") or "")
    prompt = str(body.get("prompt") or "")
    scope = body.get("scope") if isinstance(body.get("scope"), dict) else {}

    async def event_gen():
        async for ev_name, payload in chat_service.stream_turn(session_id, prompt, scope):
            if await request.is_disconnected():
                chat_service.abort(session_id)
                break
            yield {"event": ev_name, "data": json.dumps(payload, ensure_ascii=False)}

    return EventSourceResponse(event_gen())


async def api_exam_scan(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        res = await asyncio.to_thread(exam_service.scan_inbox)
        for item in res.get("added", []):
            vault_watcher.broadcast("inbox_submitted", item)
        return JSONResponse({"ok": True, **res})
    except Exception as exc:
        return _err(exc, 400)


async def api_exam_analyze(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        item_id = str(body.get("item_id") or "").strip()
        file_path = str(body.get("file_path") or "").strip()
        dpi = int(body.get("dpi") or 165)
        jpeg_quality = int(body.get("jpeg_quality") or 75)

        if item_id:
            res = await asyncio.to_thread(exam_service.analyze_item, item_id, dpi, jpeg_quality)
        elif file_path:
            res = await asyncio.to_thread(exam_service.submit_and_analyze, file_path, dpi, jpeg_quality)
        else:
            return JSONResponse({"error": "item_id 또는 file_path가 필요합니다."}, status_code=400)

        item = res["item"]
        note_path = str(item.get("output_note_path") or "")
        pdf_path = str(item.get("compressed_pdf_path") or "")
        if res.get("analysis") and note_path:
            graph_bridge.invalidate()
            rag_bridge.schedule_incremental_sync(note_path)
            vault_watcher.broadcast("exam_analyzed", item)
            vault_watcher.broadcast(
                "vault_changed",
                {"added": [p for p in (note_path, pdf_path) if p], "removed": [], "modified": []},
            )
        return JSONResponse(res)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_exam_approve(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        item_id = str(body.get("item_id") or "").strip()
        if not item_id:
            return JSONResponse({"error": "item_id가 필요합니다."}, status_code=400)
        res = await asyncio.to_thread(exam_service.approve_item, item_id)
        note_path = str(res.get("note_path") or "")
        if note_path:
            graph_bridge.invalidate()
            rag_bridge.schedule_incremental_sync(note_path)
            vault_watcher.broadcast("vault_changed", {"added": [], "removed": [], "modified": [note_path]})
        vault_watcher.broadcast("exam_updated", res["item"])
        return JSONResponse(res)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_handoff_cards_list(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    status = request.query_params.get("status", "")
    assignee = request.query_params.get("assignee", "")
    area = request.query_params.get("area", "")
    cards = await asyncio.to_thread(handoff_service.list_cards, status, assignee, area)
    review_count = (
        len(cards)
        if status == "확인 필요" and not assignee and not area
        else await asyncio.to_thread(handoff_service.count_review_needed)
    )
    return JSONResponse({
        "cards": cards,
        "review_count": review_count,
        "handoff_dir": str(config.HANDOFF_DIR),
        "schema": handoff_service.schema(),
    })


async def api_handoff_card_create(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        card = await asyncio.to_thread(handoff_service.create_card, body)
        vault_watcher.broadcast("handoff_changed", {"action": "created", "card": card})
        return JSONResponse({"ok": True, "card": card}, status_code=201)
    except Exception as exc:
        return _err(exc, 400)


async def api_handoff_card_update(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    card_id = request.path_params.get("card_id", "")
    try:
        body = await _json_body(request)
        card = await asyncio.to_thread(handoff_service.update_card, card_id, body)
        vault_watcher.broadcast("handoff_changed", {"action": "updated", "card": card})
        return JSONResponse({"ok": True, "card": card})
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_handoff_card_delete(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    card_id = request.path_params.get("card_id", "")
    try:
        res = await asyncio.to_thread(handoff_service.delete_card, card_id)
        vault_watcher.broadcast("handoff_changed", {"action": "deleted", "id": card_id})
        return JSONResponse(res)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_office_health(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    return JSONResponse(await asyncio.to_thread(office_service.health))


async def api_office_scan(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        res = await asyncio.to_thread(office_service.scan_inbox)
        for item in res.get("added", []):
            vault_watcher.broadcast("inbox_submitted", item)
        return JSONResponse({"ok": True, **res})
    except Exception as exc:
        return _err(exc, 400)


async def api_office_convert(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        item_id = str(body.get("item_id") or "").strip()
        file_path = str(body.get("file_path") or "").strip()
        category = str(body.get("category") or "수행평가").strip() or "수행평가"
        render_pdf = bool(body.get("render_pdf", True))

        if item_id:
            res = await asyncio.to_thread(office_service.convert_item, item_id, category, render_pdf)
        elif file_path:
            res = await asyncio.to_thread(office_service.submit_and_convert, file_path, category, render_pdf)
        else:
            return JSONResponse({"error": "item_id 또는 file_path가 필요합니다."}, status_code=400)

        item = res["item"]
        note_path = str(item.get("output_note_path") or "")
        pdf_path = str(item.get("compressed_pdf_path") or "")
        if res.get("conversion") and note_path:
            graph_bridge.invalidate()
            rag_bridge.schedule_incremental_sync(note_path)
            vault_watcher.broadcast("office_converted", item)
            vault_watcher.broadcast(
                "vault_changed",
                {"added": [p for p in (note_path, pdf_path) if p], "removed": [], "modified": []},
            )
        return JSONResponse(res)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_automation_status(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    limit = int(request.query_params.get("limit", "25") or 25)
    return JSONResponse(await asyncio.to_thread(automation_service.status, limit))


async def api_automation_config(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        updated = await asyncio.to_thread(automation_service.update_config, body)
        st = await asyncio.to_thread(automation_service.status, 25)
        return JSONResponse({"ok": True, "config": updated, **st})
    except Exception as exc:
        return _err(exc, 400)


async def api_automation_run_now(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request) if request.headers.get("content-length") not in (None, "0") else {}
        force_immediate = bool(body.get("force_immediate", True))
        cycle = await automation_service.run_cycle(force_immediate=force_immediate)
        st = await asyncio.to_thread(automation_service.status, 25)
        return JSONResponse({"ok": True, "cycle": cycle, "status": st})
    except Exception as exc:
        return _err(exc, 400)


async def api_chronicle(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    period = request.query_params.get("period", "all")
    start_date = request.query_params.get("start_date", "")
    end_date = request.query_params.get("end_date", "")
    category = request.query_params.get("category", "")
    include_lint = request.query_params.get("include_lint", "0") in ("1", "true", "yes")
    limit = int(request.query_params.get("limit", "200") or 200)
    try:
        data = await asyncio.to_thread(
            chronicle_service.build_chronicle,
            period,
            start_date,
            end_date,
            category,
            include_lint,
            limit,
        )
        return JSONResponse(data)
    except Exception as exc:
        return _err(exc, 400)


async def api_chronicle_retrospective(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    try:
        body = await _json_body(request)
        period = str(body.get("period") or "quarter")
        start_date = str(body.get("start_date") or "")
        end_date = str(body.get("end_date") or "")
        category = str(body.get("category") or "")
        include_lint = bool(body.get("include_lint", False))
        save_to_vault = bool(body.get("save_to_vault", False))
        target_path = str(body.get("target_path") or "")
        res = await asyncio.to_thread(
            chronicle_service.generate_retrospective,
            period,
            start_date,
            end_date,
            category,
            include_lint,
            save_to_vault,
            target_path,
        )
        saved_path = str(res.get("saved_path") or "")
        if saved_path:
            graph_bridge.invalidate()
            rag_bridge.schedule_incremental_sync(saved_path)
            vault_watcher.broadcast("vault_changed", {"added": [saved_path], "removed": [], "modified": []})
        return JSONResponse(res)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_events(request: Request) -> Response:
    if (denied := _check_auth(request)) is not None:
        return denied
    q = vault_watcher.subscribe()

    async def event_gen():
        try:
            yield {"event": "connected", "data": json.dumps({"ok": True})}
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield msg
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": "{}"}
        finally:
            vault_watcher.unsubscribe(q)

    return EventSourceResponse(event_gen())


@asynccontextmanager
async def lifespan(app: Starlette):
    await vault_watcher.start()
    await rag_bridge.start_sync_worker()
    await automation_service.start()
    yield
    await automation_service.stop()
    await rag_bridge.stop_sync_worker()
    await vault_watcher.stop()


routes = [
    Route("/api/health", api_health),
    Route("/api/config", api_config),
    Route("/api/vault/tree", api_vault_tree),
    Route("/api/notes/read", api_note_read),
    Route("/api/notes/save", api_note_save, methods=["POST"]),
    Route("/api/notes/create", api_note_create, methods=["POST"]),
    Route("/api/folders/create", api_folder_create, methods=["POST"]),
    Route("/api/entries/rename", api_entry_rename, methods=["POST"]),
    Route("/api/notes/archive", api_note_archive, methods=["POST"]),
    Route("/api/files/raw", api_file_raw),
    Route("/api/search", api_search),
    Route("/api/notes/related", api_related),
    Route("/api/notes/suggest-links", api_suggest_links, methods=["POST"]),
    Route("/api/lint", api_lint),
    Route("/api/tags", api_tags),
    Route("/api/properties", api_properties),
    Route("/api/graph/3d", api_graph_3d),
    Route("/api/graph/local", api_graph_local),
    Route("/api/recovery/list", api_recovery_list),
    Route("/api/recovery/read", api_recovery_read),
    Route("/api/recovery/restore", api_recovery_restore, methods=["POST"]),
    Route("/api/notes/timeline", api_note_timeline),
    Route("/api/notes/timeline/diff", api_note_timeline_diff),
    Route("/api/git/status", api_git_status),
    Route("/api/git/commit", api_git_commit, methods=["POST"]),
    Route("/api/plugins", api_plugins_list),
    Route("/api/plugins/{plugin_id}/toggle", api_plugin_toggle, methods=["POST"]),
    Route("/api/proposals", api_proposals_list, methods=["GET"]),
    Route("/api/proposals", api_proposal_create, methods=["POST"]),
    Route("/api/proposals/{proposal_id}", api_proposal_get),
    Route("/api/proposals/{proposal_id}/accept", api_proposal_accept, methods=["POST"]),
    Route("/api/proposals/{proposal_id}/reject", api_proposal_reject, methods=["POST"]),
    Route("/api/ui/open-note", api_ui_open_note, methods=["POST"]),
    Route("/api/inbox/items", api_inbox_items, methods=["GET"]),
    Route("/api/inbox/submit", api_inbox_submit, methods=["POST"]),
    Route("/api/chat/health", api_chat_health, methods=["GET"]),
    Route("/api/chat/config", api_chat_config, methods=["POST"]),
    Route("/api/chat/sessions", api_chat_sessions, methods=["GET"]),
    Route("/api/chat/sessions/{session_id}", api_chat_session_get, methods=["GET"]),
    Route("/api/chat/sessions/{session_id}", api_chat_session_delete, methods=["DELETE"]),
    Route("/api/chat/abort", api_chat_abort, methods=["POST"]),
    Route("/api/chat/stream", api_chat_stream, methods=["POST"]),
    Route("/api/exam/scan", api_exam_scan, methods=["POST"]),
    Route("/api/exam/analyze", api_exam_analyze, methods=["POST"]),
    Route("/api/exam/approve", api_exam_approve, methods=["POST"]),
    Route("/api/handoff/cards", api_handoff_cards_list, methods=["GET"]),
    Route("/api/handoff/cards", api_handoff_card_create, methods=["POST"]),
    Route("/api/handoff/cards/{card_id}", api_handoff_card_update, methods=["PATCH", "POST"]),
    Route("/api/handoff/cards/{card_id}", api_handoff_card_delete, methods=["DELETE"]),
    Route("/api/office/health", api_office_health, methods=["GET"]),
    Route("/api/office/scan", api_office_scan, methods=["POST"]),
    Route("/api/office/convert", api_office_convert, methods=["POST"]),
    Route("/api/automation/status", api_automation_status, methods=["GET"]),
    Route("/api/automation/config", api_automation_config, methods=["POST"]),
    Route("/api/automation/run-now", api_automation_run_now, methods=["POST"]),
    Route("/api/chronicle", api_chronicle, methods=["GET"]),
    Route("/api/chronicle/retrospective", api_chronicle_retrospective, methods=["POST"]),
    Route("/api/events", api_events),
]

middleware = [
    Middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$|^app://stratum$|^file://",
        allow_methods=["*"],
        allow_headers=["*"],
    )
]

app = Starlette(debug=False, routes=routes, middleware=middleware, lifespan=lifespan)
