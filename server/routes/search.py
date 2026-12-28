"""Search, semantic indexing, lint, tags, and properties routes."""

from __future__ import annotations

import asyncio
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route


def get_routes(srv: Any) -> list[Route]:
    async def api_search(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        q = request.query_params.get("q", "")
        mode = request.query_params.get("mode", "hybrid")
        category = request.query_params.get("category", "")
        top_k = int(request.query_params.get("top_k", "20") or 20)
        use_graph = request.query_params.get("use_graph", "1") in ("1", "true", "yes")
        include_past = request.query_params.get("include_past", "0") in ("1", "true", "yes")
        data = await asyncio.to_thread(
            srv.rag_bridge.search_notes, q, mode, category, top_k, use_graph, include_past
        )
        return JSONResponse(data)

    async def api_search_config_get(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        include_base_url = getattr(request.state, "auth_scope", "") == "ui"
        data = await asyncio.to_thread(
            srv.rag_bridge.search_index.get_public_config,
            include_base_url=include_base_url,
        )
        return JSONResponse(data)

    async def api_search_config_update(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            updated = await asyncio.to_thread(srv.rag_bridge.search_index.update_config, body)
            return JSONResponse({"ok": True, **updated})
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_search_reindex(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            embed = bool(body.get("embed", False))
            res = await asyncio.to_thread(srv.rag_bridge.search_index.reindex, embed=embed)
            return JSONResponse(res)
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_related(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        rel = request.query_params.get("path", "")
        top_k = int(request.query_params.get("top_k", "8") or 8)
        try:
            data = await asyncio.to_thread(srv.rag_bridge.get_related_notes, rel, top_k)
            return JSONResponse(data)
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except PermissionError as exc:
            return srv._err(exc, 403)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_suggest_links(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            rel = str(body.get("path") or "")
            text = str(body.get("text") or "")
            top_k = int(body.get("top_k", 6) or 6)
            data = await asyncio.to_thread(srv.rag_bridge.suggest_wikilinks, rel, text, top_k)
            return JSONResponse(data)
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_lint(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        data = await asyncio.to_thread(srv.rag_bridge.run_vault_lint)
        return JSONResponse(data)

    async def api_tags(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        return JSONResponse({"tags": await asyncio.to_thread(srv.vault_service.get_all_tags)})

    async def api_properties(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        return JSONResponse({"properties": await asyncio.to_thread(srv.vault_service.get_all_properties)})

    return [
        Route("/api/search", api_search),
        Route("/api/search/config", api_search_config_get, methods=["GET"]),
        Route("/api/search/config", api_search_config_update, methods=["POST"]),
        Route("/api/search/reindex", api_search_reindex, methods=["POST"]),
        Route("/api/notes/related", api_related),
        Route("/api/notes/suggest-links", api_suggest_links, methods=["POST"]),
        Route("/api/lint", api_lint),
        Route("/api/tags", api_tags),
        Route("/api/properties", api_properties),
    ]
