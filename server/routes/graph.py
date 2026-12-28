"""3D graph, local graph, and Hebbian synapse routes."""

from __future__ import annotations

import asyncio
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route


def get_routes(srv: Any) -> list[Route]:
    async def api_graph_3d(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        rebuild = request.query_params.get("rebuild", "0") in ("1", "true", "yes")
        data = await asyncio.to_thread(srv.graph_bridge.build_3d_graph, rebuild)
        return JSONResponse(data)

    async def api_graph_local(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        rel = request.query_params.get("path", "")
        depth = int(request.query_params.get("depth", "2") or 2)
        data = await asyncio.to_thread(srv.graph_bridge.get_local_graph, rel, depth)
        return JSONResponse(data)

    async def api_graph_synapses(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=True)) is not None:
            return denied
        limit = int(request.query_params.get("limit", "20") or 20)
        include_latent = request.query_params.get("include_latent", "0") in ("1", "true", "yes")
        items = await asyncio.to_thread(
            srv.rag_bridge.search_index.hebbian.get_top_synapses,
            limit,
            include_latent=include_latent,
        )
        return JSONResponse({"synapses": items})

    async def api_graph_synapses_decay(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            res = await asyncio.to_thread(srv.rag_bridge.search_index.hebbian.apply_decay_sweep)
            srv.graph_bridge.invalidate()
            return JSONResponse({"ok": True, **res})
        except Exception as exc:
            return srv._err(exc, 400)

    return [
        Route("/api/graph/3d", api_graph_3d),
        Route("/api/graph/local", api_graph_local),
        Route("/api/graph/synapses", api_graph_synapses),
        Route("/api/graph/synapses/decay", api_graph_synapses_decay, methods=["POST"]),
    ]
