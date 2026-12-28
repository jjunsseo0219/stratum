"""Starlette ASGI bridge server for Stratum."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import mimetypes
import os
import re
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from sse_starlette.sse import EventSourceResponse
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from . import config, onboarding
from .automation_service import AutomationService
from .chat_service import ChatService
from .chronicle_service import ChronicleService
from .graph_bridge import GraphBridge
from .inbox_service import InboxService
from .plugin_loader import PluginLoader
from .plugin_runtime import PluginContext, PluginRuntime
from .proposals import ConflictError, ProposalStore
from .rag_bridge import RagBridge
from .vault_service import VaultService, VaultWatcher

logger = logging.getLogger("stratum.server")
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB
_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_ALLOWED_ORIGIN_REGEX = r"^app://stratum$|^http://(localhost|127\.0\.0\.1):5173$"
_ALLOWED_ORIGIN_RE = re.compile(_ALLOWED_ORIGIN_REGEX)
_EXTRA_ORIGINS = [
    o.strip()
    for o in os.environ.get("STRATUM_ALLOWED_ORIGINS", "").split(",")
    if o.strip()
]


def _is_trusted_origin(origin: str) -> bool:
    orig = (origin or "").strip()
    if not orig:
        return False
    if orig in _EXTRA_ORIGINS:
        return True
    return bool(_ALLOWED_ORIGIN_RE.match(orig))

vault_service = VaultService()
rag_bridge = RagBridge(vault_service)
graph_bridge = GraphBridge(vault_service, search_index=rag_bridge.search_index)
plugin_loader = PluginLoader()
proposal_store = ProposalStore(vault_service)
inbox_service = InboxService(plugin_loader=plugin_loader)
chat_service = ChatService(rag_bridge, plugin_loader)
vault_watcher = VaultWatcher(
    vault_service,
    interval=1.5,
    on_change=rag_bridge.search_index.mark_dirty,
)
chronicle_service = ChronicleService(vault_service, graph_bridge)


def _check_auth(
    request: Request,
    *,
    allow_agent: bool = False,
    ticket_scope: str | None = None,
) -> JSONResponse | None:
    if request.url.path == "/api/health":
        return None

    if request.method.upper() in _STATE_CHANGING_METHODS:
        sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
        if sec_fetch_site == "cross-site":
            # Electron production UI uses app://stratum -> http://127.0.0.1:<port>, which
            # Chromium marks as Sec-Fetch-Site: cross-site while sending Origin: app://stratum.
            origin = request.headers.get("origin") or ""
            if not _is_trusted_origin(origin):
                return JSONResponse({"error": "Cross-site request blocked"}, status_code=403)

    if not config.AUTH_TOKEN and config.ALLOW_INSECURE_NO_AUTH:
        request.state.auth_scope = "ui"
        return None

    tok = request.headers.get("X-Stratum-Token") or ""
    if tok:
        if config.AUTH_TOKEN and hmac.compare_digest(tok, config.AUTH_TOKEN):
            request.state.auth_scope = "ui"
            return None
        if config.AGENT_TOKEN and hmac.compare_digest(tok, config.AGENT_TOKEN):
            if allow_agent:
                request.state.auth_scope = "agent"
                return None
            return JSONResponse({"error": "Forbidden: UI token required"}, status_code=403)
        return JSONResponse({"error": "Unauthorized"}, status_code=401)

    if ticket_scope is not None:
        ticket = request.query_params.get("ticket") or ""
        if ticket and config.verify_scoped_ticket(ticket, ticket_scope):
            request.state.auth_scope = f"ticket:{ticket_scope}"
            return None

    return JSONResponse({"error": "Unauthorized"}, status_code=401)


def _sanitize_error_text(text: str) -> str:
    msg = str(text or "")
    for root in (config.VAULT_ROOT, config.APP_DATA_DIR, config.INBOX_DIR, config.PROJECT_ROOT):
        for variant in (str(root), str(root).replace("\\", "/")):
            if variant and variant in msg:
                msg = msg.replace(variant, "<redacted>")
    return msg


def _error_code_for_exc(exc: Exception) -> str:
    if isinstance(exc, FileNotFoundError):
        return "NOT_FOUND"
    if isinstance(exc, PermissionError):
        return "FORBIDDEN"
    if isinstance(exc, ConflictError):
        return "CONFLICT"
    if isinstance(exc, FileExistsError):
        return "ALREADY_EXISTS"
    return "INVALID_REQUEST"


def _err(exc: Exception, status: int = 400) -> JSONResponse:
    expected = (ValueError, ConflictError, PermissionError, FileNotFoundError, FileExistsError)
    if isinstance(exc, expected):
        return JSONResponse(
            {
                "error": _sanitize_error_text(str(exc)),
                "error_code": _error_code_for_exc(exc),
            },
            status_code=status,
        )
    logger.exception("Unhandled error in Stratum API")
    return JSONResponse(
        {"error": "Internal server error"},
        status_code=500 if status == 400 else status,
    )


class _UnsupportedMediaTypeError(Exception):
    pass


async def _json_body(request: Request) -> dict[str, Any]:
    raw_bytes = await request.body()
    if not raw_bytes or not raw_bytes.strip():
        return {}
    ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if ctype != "application/json":
        raise _UnsupportedMediaTypeError("Content-Type must be application/json")
    data = json.loads(raw_bytes.decode("utf-8"))
    return data if isinstance(data, dict) else {}


plugin_runtime = PluginRuntime(
    PluginContext(
        config=config,
        vault_service=vault_service,
        rag_bridge=rag_bridge,
        graph_bridge=graph_bridge,
        inbox_service=inbox_service,
        plugin_loader=plugin_loader,
        chat_service=chat_service,
        vault_watcher=vault_watcher,
        check_auth=_check_auth,
        json_body=_json_body,
        err=_err,
    )
)
automation_service = AutomationService(
    vault_service=vault_service,
    rag_bridge=rag_bridge,
    graph_bridge=graph_bridge,
    plugin_loader=plugin_loader,
    proposal_store=proposal_store,
    inbox_service=inbox_service,
    vault_watcher=vault_watcher,
    plugin_runtime=plugin_runtime,
)


async def api_health(request: Request) -> Response:
    return JSONResponse({"status": "ok", "app": "stratum"})


def _gather_status() -> dict[str, Any]:
    pending_count = len(proposal_store.list_proposals("pending"))
    queued_inbox = len(inbox_service.list_items("queued"))
    plugin_metrics = plugin_runtime.collect_status_metrics()
    review_exams = int(plugin_metrics.get("review_exams", 0) or 0)
    review_handoffs = int(plugin_metrics.get("review_handoffs", 0) or 0)
    auto_cfg = automation_service.get_config()
    auto_last = automation_service.status(limit=1).get("last_run_at", "")
    sync_status = rag_bridge.get_sync_status()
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
            "worker_running": automation_service.is_running(),
            "last_run_at": auto_last,
        },
        "sync": sync_status,
    }


async def api_status(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    payload = await asyncio.to_thread(_gather_status)
    if getattr(request.state, "auth_scope", "") == "ui":
        payload["vault_root"] = str(config.VAULT_ROOT)
    return JSONResponse(payload)


async def api_auth_ticket(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        scope = str(body.get("scope") or "").strip().lower()
        ticket = config.issue_scoped_ticket(scope, ttl_sec=900)
        return JSONResponse({"ok": True, "scope": scope, "ticket": ticket, "expires_in": 900})
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except Exception as exc:
        return _err(exc, 400)


async def api_config(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    data = await asyncio.to_thread(vault_service.load_obsidian_config)
    if getattr(request.state, "auth_scope", "") != "ui":
        data = {k: v for k, v in data.items() if k != "vault_root"}
    return JSONResponse(data)


async def api_vault_tree(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    include_past = request.query_params.get("include_past", "0") in ("1", "true", "yes")
    data = await asyncio.to_thread(vault_service.list_vault_tree, include_past)
    if getattr(request.state, "auth_scope", "") != "ui":
        data = {k: v for k, v in data.items() if k != "vault_root"}
    return JSONResponse(data)


async def api_note_read(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    rel = request.query_params.get("path", "")
    is_preview = request.query_params.get("preview", "0") in ("1", "true", "yes")
    try:
        data = await asyncio.to_thread(vault_service.read_note, rel)
        if not is_preview:
            try:
                boosted = await asyncio.to_thread(rag_bridge.search_index.hebbian.record_note_access, data["path"])
                if boosted:
                    graph_bridge.invalidate()
            except Exception:
                pass
        return JSONResponse(data)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_note_save(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel = str(body.get("path") or "")
        content = str(body.get("content") if body.get("content") is not None else "")
        record_recovery = bool(body.get("record_recovery", True))
        res = await asyncio.to_thread(vault_service.save_note, rel, content, record_recovery)
        if "mtime_ns" in res:
            vault_watcher.mark_internal_mtime(res["path"], res["mtime_ns"])
        if res.get("graph_dirty", True):
            graph_bridge.invalidate()
        await asyncio.to_thread(rag_bridge.schedule_incremental_sync, res["path"])
        return JSONResponse(res)
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_note_create(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel = str(body.get("path") or "")
        content = str(body.get("content") or "")
        res = await asyncio.to_thread(vault_service.create_note, rel, content)
        if "mtime_ns" in res:
            vault_watcher.mark_internal_mtime(res["path"], res["mtime_ns"])
        graph_bridge.invalidate()
        await asyncio.to_thread(rag_bridge.schedule_incremental_sync, res["path"])
        vault_watcher.broadcast("vault_changed", {"added": [res["path"]], "removed": [], "modified": []})
        return JSONResponse(res)
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except FileExistsError as exc:
        return _err(exc, 409)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_folder_create(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel = str(body.get("path") or "")
        res = await asyncio.to_thread(vault_service.create_folder, rel)
        vault_watcher.broadcast("vault_changed", {"added": [res["path"]], "removed": [], "modified": []})
        return JSONResponse(res)
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_entry_rename(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        old_rel = str(body.get("old_path") or "")
        new_rel = str(body.get("new_path") or "")
        update_links = bool(body.get("update_links", True))
        res = await asyncio.to_thread(vault_service.rename_entry, old_rel, new_rel, update_links)
        graph_bridge.invalidate()
        await asyncio.to_thread(rag_bridge.schedule_incremental_sync, res["new_path"])
        for u in res.get("updated_links_files", []):
            await asyncio.to_thread(rag_bridge.schedule_incremental_sync, u)
        vault_watcher.broadcast(
            "vault_changed",
            {"added": [res["new_path"]], "removed": [res["old_path"]], "modified": res.get("updated_links_files", [])},
        )
        return JSONResponse(res)
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except FileExistsError as exc:
        return _err(exc, 409)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_entry_delete(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel = str(body.get("path") or "")
        res = await asyncio.to_thread(vault_service.delete_entry, rel)
        graph_bridge.invalidate()
        vault_watcher.broadcast("vault_changed", {"added": [], "removed": [res["deleted_path"]], "modified": []})
        return JSONResponse(res)
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_note_archive(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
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
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_file_raw(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False, ticket_scope="raw")) is not None:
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
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_search(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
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


async def api_search_config_get(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    include_base_url = getattr(request.state, "auth_scope", "") == "ui"
    data = await asyncio.to_thread(rag_bridge.search_index.get_public_config, include_base_url=include_base_url)
    return JSONResponse(data)


async def api_search_config_update(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        updated = await asyncio.to_thread(rag_bridge.search_index.update_config, body)
        return JSONResponse({"ok": True, **updated})
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except Exception as exc:
        return _err(exc, 400)


async def api_search_reindex(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        embed = bool(body.get("embed", False))
        res = await asyncio.to_thread(rag_bridge.search_index.reindex, embed=embed)
        return JSONResponse(res)
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except Exception as exc:
        return _err(exc, 400)


async def api_related(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    rel = request.query_params.get("path", "")
    top_k = int(request.query_params.get("top_k", "8") or 8)
    try:
        data = await asyncio.to_thread(rag_bridge.get_related_notes, rel, top_k)
        return JSONResponse(data)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_suggest_links(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel = str(body.get("path") or "")
        text = str(body.get("text") or "")
        top_k = int(body.get("top_k", 6) or 6)
        data = await asyncio.to_thread(rag_bridge.suggest_wikilinks, rel, text, top_k)
        return JSONResponse(data)
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except Exception as exc:
        return _err(exc, 400)


async def api_lint(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    data = await asyncio.to_thread(rag_bridge.run_vault_lint)
    return JSONResponse(data)


async def api_tags(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    return JSONResponse({"tags": await asyncio.to_thread(vault_service.get_all_tags)})


async def api_properties(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    return JSONResponse({"properties": await asyncio.to_thread(vault_service.get_all_properties)})


async def api_graph_3d(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    rebuild = request.query_params.get("rebuild", "0") in ("1", "true", "yes")
    data = await asyncio.to_thread(graph_bridge.build_3d_graph, rebuild)
    return JSONResponse(data)


async def api_graph_local(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    rel = request.query_params.get("path", "")
    depth = int(request.query_params.get("depth", "2") or 2)
    data = await asyncio.to_thread(graph_bridge.get_local_graph, rel, depth)
    return JSONResponse(data)


async def api_graph_synapses(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    limit = int(request.query_params.get("limit", "20") or 20)
    include_latent = request.query_params.get("include_latent", "0") in ("1", "true", "yes")
    items = await asyncio.to_thread(
        rag_bridge.search_index.hebbian.get_top_synapses,
        limit,
        include_latent=include_latent,
    )
    return JSONResponse({"synapses": items})


async def api_graph_synapses_decay(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        res = await asyncio.to_thread(rag_bridge.search_index.hebbian.apply_decay_sweep)
        graph_bridge.invalidate()
        return JSONResponse({"ok": True, **res})
    except Exception as exc:
        return _err(exc, 400)


async def api_recovery_list(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    rel = request.query_params.get("path", "")
    items = await asyncio.to_thread(vault_service.list_recovery_snapshots, rel)
    return JSONResponse({"snapshots": items})


async def api_recovery_read(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    snap_id = request.query_params.get("id", "")
    try:
        return JSONResponse(await asyncio.to_thread(vault_service.read_recovery_snapshot, snap_id))
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_recovery_restore(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        rel = str(body.get("path") or "")
        snap_id = str(body.get("id") or "")
        res = await asyncio.to_thread(vault_service.restore_recovery_snapshot, rel, snap_id)
        graph_bridge.invalidate()
        return JSONResponse(res)
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_note_timeline(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    rel = request.query_params.get("path", "")
    try:
        return JSONResponse(await asyncio.to_thread(vault_service.get_note_timeline, rel))
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_note_timeline_diff(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    rel = request.query_params.get("path", "")
    source = request.query_params.get("source", "")
    ref = request.query_params.get("ref", "")
    try:
        return JSONResponse(await asyncio.to_thread(vault_service.get_note_timeline_diff, rel, source, ref))
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_git_status(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    return JSONResponse(await asyncio.to_thread(vault_service.git_status))


async def api_git_commit(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        msg = str(body.get("message") or "")
        res = await asyncio.to_thread(vault_service.git_commit, msg)
        if res.get("ok"):
            graph_bridge.invalidate()
        return JSONResponse(res, status_code=200 if res.get("ok") else 400)
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except Exception as exc:
        return _err(exc, 400)


async def api_plugins_list(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    plugins = await asyncio.to_thread(plugin_loader.list_plugins)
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


def _reset_plugin_workers() -> None:
    plugin_runtime.invalidate()


MAX_PLUGIN_ZIP_BYTES = 30 * 1024 * 1024


async def _read_uploaded_plugin_zip(request: Request) -> Path:
    raw_len = request.headers.get("content-length")
    if raw_len and raw_len.isdigit() and int(raw_len) > MAX_PLUGIN_ZIP_BYTES + (1024 * 1024):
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
                    if total > MAX_PLUGIN_ZIP_BYTES:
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
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    tmp_path: Path | None = None
    try:
        tmp_path = await _read_uploaded_plugin_zip(request)
        res = await asyncio.to_thread(plugin_loader.inspect_plugin_zip, tmp_path)
        return JSONResponse(res, status_code=200)
    except OverflowError as exc:
        return JSONResponse({"error": str(exc)}, status_code=413)
    except Exception as exc:
        return _err(exc, 400)
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


async def api_plugin_install(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    tmp_path: Path | None = None
    try:
        tmp_path = await _read_uploaded_plugin_zip(request)
        res = await asyncio.to_thread(plugin_loader.install_plugin_from_zip, tmp_path)
        _reset_plugin_workers()
        return JSONResponse({"ok": True, "plugin": res}, status_code=201)
    except OverflowError as exc:
        return JSONResponse({"error": str(exc)}, status_code=413)
    except Exception as exc:
        return _err(exc, 400)
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


async def api_plugin_uninstall(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    plugin_id = request.path_params.get("plugin_id", "")
    try:
        res = await asyncio.to_thread(plugin_loader.uninstall_plugin, plugin_id)
        _reset_plugin_workers()
        return JSONResponse(res)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_plugin_toggle(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    plugin_id = request.path_params.get("plugin_id", "")
    try:
        body = await _json_body(request)
        if "enabled" not in body or not isinstance(body["enabled"], bool):
            return JSONResponse({"error": "enabled (boolean) is required"}, status_code=400)
        res = await asyncio.to_thread(plugin_loader.set_enabled, plugin_id, body["enabled"])
        _reset_plugin_workers()
        return JSONResponse({"ok": True, "plugin": res})
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_proposals_list(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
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
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    proposal_id = request.path_params.get("proposal_id", "")
    try:
        return JSONResponse(await asyncio.to_thread(proposal_store.get_proposal, proposal_id))
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_proposal_create(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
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
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_proposal_accept(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    proposal_id = request.path_params.get("proposal_id", "")
    try:
        body = await _json_body(request)
        force = bool(body.get("force", False))
        note = str(body.get("note") or "")
        raw_final = body.get("final_content")
        final_content = None if raw_final is None else str(raw_final)
        # Always attribute UI acceptance to "user" server-side (prevent spoofing).
        res = await asyncio.to_thread(
            proposal_store.accept_proposal,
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
            vault_watcher.mark_internal_mtime(rel, save_res["mtime_ns"])
        graph_bridge.invalidate()
        await asyncio.to_thread(rag_bridge.schedule_incremental_sync, rel)
        vault_watcher.broadcast("proposal_updated", summary)
        vault_watcher.broadcast("vault_changed", {"added": [], "removed": [], "modified": [rel]})
        return JSONResponse({"ok": True, **res})
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except ConflictError as exc:
        return _err(exc, 409)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_proposal_reject(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    proposal_id = request.path_params.get("proposal_id", "")
    try:
        body = await _json_body(request)
        note = str(body.get("note") or "")
        res = await asyncio.to_thread(proposal_store.reject_proposal, proposal_id, note)
        vault_watcher.broadcast("proposal_updated", res["proposal"])
        return JSONResponse({"ok": True, **res})
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_proposal_batch(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        action = str(body.get("action") or "").strip().lower()
        if action not in ("accept", "reject"):
            return JSONResponse({"error": "action은 'accept' 또는 'reject'여야 합니다."}, status_code=400)
        raw_ids = body.get("ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            return JSONResponse({"error": "처리할 제안 목록(ids)이 비어 있습니다."}, status_code=400)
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
                        proposal_store.accept_proposal,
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
                        vault_watcher.mark_internal_mtime(summary["path"], save_res["mtime_ns"])
                    modified_paths.append(summary["path"])
                    await asyncio.to_thread(rag_bridge.schedule_incremental_sync, summary["path"])
                    vault_watcher.broadcast("proposal_updated", summary)
                else:
                    res = await asyncio.to_thread(proposal_store.reject_proposal, pid, note)
                    vault_watcher.broadcast("proposal_updated", res["proposal"])
                succeeded.append(pid)
            except ConflictError:
                conflicts.append(pid)
            except Exception as exc:
                errors.append({"id": pid, "error": _sanitize_error_text(str(exc))})

        if modified_paths:
            graph_bridge.invalidate()
            vault_watcher.broadcast(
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
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except Exception as exc:
        return _err(exc, 400)


async def api_ui_open_note(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    try:
        body = await _json_body(request)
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
        vault_watcher.broadcast("open_note_requested", payload)
        return JSONResponse({"ok": True, **payload})
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_inbox_items(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    status = request.query_params.get("status", "all")
    plugin_id = request.query_params.get("plugin_id", "")
    items = await asyncio.to_thread(inbox_service.list_items, status, plugin_id)
    queued_count = (
        len(items)
        if status.lower() == "queued" and not plugin_id
        else await asyncio.to_thread(lambda: len(inbox_service.list_items("queued")))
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
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    try:
        body = await _json_body(request)
        file_path = str(body.get("file_path") or "")
        plugin_id = str(body.get("plugin_id") or "general")
        copy_to_inbox = bool(body.get("copy_to_inbox", True))
        res = await asyncio.to_thread(inbox_service.submit_file, file_path, plugin_id, copy_to_inbox)
        if not res["duplicate"]:
            vault_watcher.broadcast("inbox_submitted", res["item"])
        return JSONResponse(res, status_code=200 if res["duplicate"] else 201)
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_inbox_upload(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    raw_len = request.headers.get("content-length")
    if raw_len and raw_len.isdigit() and int(raw_len) > MAX_UPLOAD_BYTES + (1024 * 1024):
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
                    if total > MAX_UPLOAD_BYTES:
                        raise OverflowError("File too large (max 50MB)")
                    out_f.write(chunk)
        finally:
            try:
                await upload.close()
            except Exception:
                pass

        res = await asyncio.to_thread(inbox_service.stage_uploaded_file, filename, tmp_path, plugin_id)
        if not res["duplicate"]:
            vault_watcher.broadcast("inbox_submitted", res["item"])
        return JSONResponse(res, status_code=200 if res["duplicate"] else 201)
    except OverflowError as exc:
        return JSONResponse({"error": str(exc)}, status_code=413)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


async def api_chat_health(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    return JSONResponse(await asyncio.to_thread(chat_service.health))


async def api_chat_config(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        cli_command = str(body.get("cli_command") or "")
        raw_args = body.get("extra_args")
        extra_args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
        model = str(body.get("model") or "")
        provider = str(body["provider"]) if "provider" in body and body["provider"] is not None else None
        base_url = str(body["base_url"]) if "base_url" in body and body["base_url"] is not None else None
        api_key = str(body["api_key"]) if "api_key" in body and body["api_key"] is not None else None
        clear_api_key = bool(body.get("clear_api_key", False))
        res = await asyncio.to_thread(
            chat_service.update_config,
            cli_command,
            extra_args,
            model,
            provider=provider,
            base_url=base_url,
            api_key=api_key,
            clear_api_key=clear_api_key,
        )
        return JSONResponse({"ok": True, **res})
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except Exception as exc:
        return _err(exc, 400)


async def api_chat_test(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        res = await chat_service.test_connection()
        return JSONResponse(res)
    except Exception as exc:
        return _err(exc, 400)


async def api_chat_sessions(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    sessions = await asyncio.to_thread(chat_service.list_sessions)
    return JSONResponse({"sessions": sessions})


async def api_chat_session_get(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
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
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    sid = request.path_params.get("session_id", "")
    try:
        return JSONResponse(await asyncio.to_thread(chat_service.delete_session, sid))
    except FileNotFoundError as exc:
        return _err(exc, 404)
    except Exception as exc:
        return _err(exc, 400)


async def api_chat_abort(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        sid = str(body.get("session_id") or "")
        return JSONResponse(chat_service.abort(sid))
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except Exception as exc:
        return _err(exc, 400)


async def api_chat_stream(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except Exception as exc:
        return _err(exc, 400)
    session_id = str(body.get("session_id") or "")
    prompt = str(body.get("prompt") or "")
    scope = body.get("scope") if isinstance(body.get("scope"), dict) else {}
    raw_lang = str(body.get("lang") or request.headers.get("accept-language") or "en")

    async def event_gen():
        async for ev_name, payload in chat_service.stream_turn(session_id, prompt, scope, lang=raw_lang):
            if await request.is_disconnected():
                chat_service.abort(session_id)
                break
            yield {"event": ev_name, "data": json.dumps(payload, ensure_ascii=False)}

    return EventSourceResponse(event_gen())


async def api_plugin_dispatch(request: Request) -> Response:
    return await plugin_runtime.dispatch_request(request)


async def api_automation_status(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    limit = int(request.query_params.get("limit", "25") or 25)
    return JSONResponse(await asyncio.to_thread(automation_service.status, limit))


async def api_automation_config(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    try:
        body = await _json_body(request)
        updated = await asyncio.to_thread(automation_service.update_config, body)
        st = await asyncio.to_thread(automation_service.status, 25)
        return JSONResponse({"ok": True, "config": updated, **st})
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except Exception as exc:
        return _err(exc, 400)


async def api_automation_run_now(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
        return denied
    try:
        body = await _json_body(request)
        force_immediate = bool(body.get("force_immediate", True))
        cycle = await automation_service.run_cycle(force_immediate=force_immediate)
        st = await asyncio.to_thread(automation_service.status, 25)
        return JSONResponse({"ok": True, "cycle": cycle, "status": st})
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except Exception as exc:
        return _err(exc, 400)


async def api_chronicle(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=True)) is not None:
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
    if (denied := _check_auth(request, allow_agent=True)) is not None:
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
        is_agent = getattr(request.state, "auth_scope", "") == "agent"

        if save_to_vault and is_agent:
            # Governance: agent callers must route vault writes through ProposalStore.
            res = await asyncio.to_thread(
                chronicle_service.generate_retrospective,
                period,
                start_date,
                end_date,
                category,
                include_lint,
                False,
                target_path,
            )
            rel_posix = str(res["suggested_path"])
            label = str(res["period_label"])
            record = await asyncio.to_thread(
                proposal_store.create_proposal,
                rel_posix,
                res["markdown"],
                f"Chronicle 회고 생성 ({label})",
                "mcp",
                False,
            )
            eval_res = await asyncio.to_thread(automation_service.evaluate_proposal, record["id"])
            summary = eval_res["proposal"]
            auto_ok = bool(eval_res["auto_approved"])
            if auto_ok:
                graph_bridge.invalidate()
                await asyncio.to_thread(rag_bridge.schedule_incremental_sync, rel_posix)
                vault_watcher.broadcast("vault_changed", {"added": [rel_posix], "removed": [], "modified": []})
            else:
                vault_watcher.broadcast("proposal_created", summary)
            res["saved"] = auto_ok
            res["saved_path"] = rel_posix if auto_ok else ""
            res["proposed"] = not auto_ok
            res["proposal"] = summary
            return JSONResponse(res)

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
            await asyncio.to_thread(rag_bridge.schedule_incremental_sync, saved_path)
            vault_watcher.broadcast("vault_changed", {"added": [saved_path], "removed": [], "modified": []})
        return JSONResponse(res)
    except _UnsupportedMediaTypeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=415)
    except PermissionError as exc:
        return _err(exc, 403)
    except Exception as exc:
        return _err(exc, 400)


async def api_mcp_snippet(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False)) is not None:
        return denied
    return JSONResponse(onboarding.build_mcp_snippet())


async def api_events(request: Request) -> Response:
    if (denied := _check_auth(request, allow_agent=False, ticket_scope="events")) is not None:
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
    if os.environ.get("STRATUM_DISABLE_LEGACY_MIGRATION", "").strip() != "1":
        try:
            migrated = await asyncio.to_thread(config.migrate_legacy_global_state_if_needed)
            if migrated:
                logger.info("Migrated legacy global app data into vault-isolated folder: %s", config.VAULT_DATA_DIR)
        except Exception:
            logger.exception("Failed to migrate legacy global state (continuing startup)")
    try:
        created = await asyncio.to_thread(onboarding.seed_welcome_note_if_empty)
        if created:
            logger.info("Seeded welcome setup note: %s", created)
    except Exception:
        logger.exception("Failed to seed welcome setup note (continuing startup)")
    await vault_watcher.start()
    await rag_bridge.start_sync_worker()
    await automation_service.start()
    yield
    await automation_service.stop()
    await rag_bridge.stop_sync_worker()
    await vault_watcher.stop()


routes = [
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
    Route("/api/search", api_search),
    Route("/api/search/config", api_search_config_get, methods=["GET"]),
    Route("/api/search/config", api_search_config_update, methods=["POST"]),
    Route("/api/search/reindex", api_search_reindex, methods=["POST"]),
    Route("/api/notes/related", api_related),
    Route("/api/notes/suggest-links", api_suggest_links, methods=["POST"]),
    Route("/api/lint", api_lint),
    Route("/api/tags", api_tags),
    Route("/api/properties", api_properties),
    Route("/api/graph/3d", api_graph_3d),
    Route("/api/graph/local", api_graph_local),
    Route("/api/graph/synapses", api_graph_synapses),
    Route("/api/graph/synapses/decay", api_graph_synapses_decay, methods=["POST"]),
    Route("/api/recovery/list", api_recovery_list),
    Route("/api/recovery/read", api_recovery_read),
    Route("/api/recovery/restore", api_recovery_restore, methods=["POST"]),
    Route("/api/notes/timeline", api_note_timeline),
    Route("/api/notes/timeline/diff", api_note_timeline_diff),
    Route("/api/git/status", api_git_status),
    Route("/api/git/commit", api_git_commit, methods=["POST"]),
    Route("/api/plugins", api_plugins_list),
    Route("/api/plugins/inspect", api_plugin_inspect, methods=["POST"]),
    Route("/api/plugins/install", api_plugin_install, methods=["POST"]),
    Route("/api/plugins/{plugin_id}/toggle", api_plugin_toggle, methods=["POST"]),
    Route("/api/plugins/{plugin_id}", api_plugin_uninstall, methods=["DELETE"]),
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
    Route("/api/chat/health", api_chat_health, methods=["GET"]),
    Route("/api/chat/config", api_chat_config, methods=["POST"]),
    Route("/api/chat/test", api_chat_test, methods=["POST"]),
    Route("/api/chat/sessions", api_chat_sessions, methods=["GET"]),
    Route("/api/chat/sessions/{session_id}", api_chat_session_get, methods=["GET"]),
    Route("/api/chat/sessions/{session_id}", api_chat_session_delete, methods=["DELETE"]),
    Route("/api/chat/abort", api_chat_abort, methods=["POST"]),
    Route("/api/chat/stream", api_chat_stream, methods=["POST"]),
    Route("/api/automation/status", api_automation_status, methods=["GET"]),
    Route("/api/automation/config", api_automation_config, methods=["POST"]),
    Route("/api/automation/run-now", api_automation_run_now, methods=["POST"]),
    Route("/api/chronicle", api_chronicle, methods=["GET"]),
    Route("/api/chronicle/retrospective", api_chronicle_retrospective, methods=["POST"]),
    Route("/api/events", api_events),
    Route("/api/{plugin_path:path}", api_plugin_dispatch, methods=["GET", "POST", "PATCH", "PUT", "DELETE"]),
]

middleware = [
    Middleware(
        CORSMiddleware,
        allow_origins=_EXTRA_ORIGINS,
        allow_origin_regex=_ALLOWED_ORIGIN_REGEX,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Stratum-Token", "Accept"],
    )
]

app = Starlette(debug=False, routes=routes, middleware=middleware, lifespan=lifespan)
