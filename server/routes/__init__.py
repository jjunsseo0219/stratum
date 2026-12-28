"""Modular Starlette route builders for the Stratum backend API."""

from __future__ import annotations

from typing import Any

from starlette.routing import Route

from . import automation, chat, chronicle, graph, plugins, proposals, search, vault


def build_routes(srv: Any) -> list[Route]:
    """Assemble all API routes in exact precedence order (plugin catch-all last)."""
    return [
        *vault.get_routes(srv),
        *search.get_routes(srv),
        *graph.get_routes(srv),
        *plugins.get_routes(srv),
        *proposals.get_routes(srv),
        *chat.get_routes(srv),
        *automation.get_routes(srv),
        *chronicle.get_routes(srv),
        *plugins.get_catchall_routes(srv),
    ]
