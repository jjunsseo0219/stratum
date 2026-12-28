"""Chronicle timeline, retrospective generation, and SSE event stream routes."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from sse_starlette.sse import EventSourceResponse
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route


def get_routes(srv: Any) -> list[Route]:
    async def api_chronicle(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        period = request.query_params.get("period", "all")
        start_date = request.query_params.get("start_date", "")
        end_date = request.query_params.get("end_date", "")
        category = request.query_params.get("category", "")
        include_lint = request.query_params.get("include_lint", "0") in ("1", "true", "yes")
        limit = int(request.query_params.get("limit", "200") or 200)
        try:
            data = await asyncio.to_thread(
                srv.chronicle_service.build_chronicle,
                period,
                start_date,
                end_date,
                category,
                include_lint,
                limit,
            )
            return JSONResponse(data)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_chronicle_retrospective(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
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
                    srv.chronicle_service.generate_retrospective,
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
                    srv.proposal_store.create_proposal,
                    rel_posix,
                    res["markdown"],
                    f"Chronicle retrospective ({label})",
                    "mcp",
                    False,
                )
                eval_res = await asyncio.to_thread(srv.automation_service.evaluate_proposal, record["id"])
                summary = eval_res["proposal"]
                auto_ok = bool(eval_res["auto_approved"])
                if auto_ok:
                    srv.graph_bridge.invalidate()
                    await asyncio.to_thread(srv.rag_bridge.schedule_incremental_sync, rel_posix)
                    srv.vault_watcher.broadcast("vault_changed", {"added": [rel_posix], "removed": [], "modified": []})
                else:
                    srv.vault_watcher.broadcast("proposal_created", summary)
                res["saved"] = auto_ok
                res["saved_path"] = rel_posix if auto_ok else ""
                res["proposed"] = not auto_ok
                res["proposal"] = summary
                return JSONResponse(res)

            res = await asyncio.to_thread(
                srv.chronicle_service.generate_retrospective,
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
                srv.graph_bridge.invalidate()
                await asyncio.to_thread(srv.rag_bridge.schedule_incremental_sync, saved_path)
                srv.vault_watcher.broadcast("vault_changed", {"added": [saved_path], "removed": [], "modified": []})
            return JSONResponse(res)
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_events(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False, ticket_scope="events")) is not None:
            return denied
        q = srv.vault_watcher.subscribe()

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
                srv.vault_watcher.unsubscribe(q)

        return EventSourceResponse(event_gen())

    return [
        Route("/api/chronicle", api_chronicle, methods=["GET"]),
        Route("/api/chronicle/retrospective", api_chronicle_retrospective, methods=["POST"]),
        Route("/api/events", api_events),
    ]
