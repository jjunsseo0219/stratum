"""Starlette ASGI bridge server composition root for Stratum."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import sys
from contextlib import asynccontextmanager
from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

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
from .routes import build_routes
from .vault_service import VaultService, VaultWatcher

logger = logging.getLogger("stratum.server")
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB
MAX_PLUGIN_ZIP_BYTES = 30 * 1024 * 1024  # 30 MB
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


def _reset_plugin_workers() -> None:
    plugin_runtime.invalidate()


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


routes = build_routes(sys.modules[__name__])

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
