"""Automation worker status, configuration, and manual trigger routes."""

from __future__ import annotations

import asyncio
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route


def get_routes(srv: Any) -> list[Route]:
    async def api_automation_status(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        limit = int(request.query_params.get("limit", "25") or 25)
        return JSONResponse(await asyncio.to_thread(srv.automation_service.status, limit))

    async def api_automation_config(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            updated = await asyncio.to_thread(srv.automation_service.update_config, body)
            st = await asyncio.to_thread(srv.automation_service.status, 25)
            return JSONResponse({"ok": True, "config": updated, **st})
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_automation_run_now(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            force_immediate = bool(body.get("force_immediate", True))
            cycle = await srv.automation_service.run_cycle(force_immediate=force_immediate)
            st = await asyncio.to_thread(srv.automation_service.status, 25)
            return JSONResponse({"ok": True, "cycle": cycle, "status": st})
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except Exception as exc:
            return srv._err(exc, 400)

    return [
        Route("/api/automation/status", api_automation_status, methods=["GET"]),
        Route("/api/automation/config", api_automation_config, methods=["POST"]),
        Route("/api/automation/run-now", api_automation_run_now, methods=["POST"]),
    ]
