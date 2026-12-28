"""AI chat provider configuration, sessions, and streaming routes."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from sse_starlette.sse import EventSourceResponse
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route


def get_routes(srv: Any) -> list[Route]:
    async def api_chat_health(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        return JSONResponse(await asyncio.to_thread(srv.chat_service.health))

    async def api_chat_config(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            cli_command = str(body.get("cli_command") or "")
            raw_args = body.get("extra_args")
            extra_args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
            model = str(body.get("model") or "")
            provider = str(body["provider"]) if "provider" in body and body["provider"] is not None else None
            base_url = str(body["base_url"]) if "base_url" in body and body["base_url"] is not None else None
            api_key = str(body["api_key"]) if "api_key" in body and body["api_key"] is not None else None
            clear_api_key = bool(body.get("clear_api_key", False))
            res = await asyncio.to_thread(
                srv.chat_service.update_config,
                cli_command,
                extra_args,
                model,
                provider=provider,
                base_url=base_url,
                api_key=api_key,
                clear_api_key=clear_api_key,
            )
            return JSONResponse({"ok": True, **res})
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_chat_test(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            res = await srv.chat_service.test_connection()
            return JSONResponse(res)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_chat_sessions(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        sessions = await asyncio.to_thread(srv.chat_service.list_sessions)
        return JSONResponse({"sessions": sessions})

    async def api_chat_session_get(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        sid = request.path_params.get("session_id", "")
        try:
            msgs = await asyncio.to_thread(srv.chat_service.get_session_messages, sid)
            return JSONResponse({"id": sid, "messages": msgs})
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_chat_session_delete(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        sid = request.path_params.get("session_id", "")
        try:
            return JSONResponse(await asyncio.to_thread(srv.chat_service.delete_session, sid))
        except FileNotFoundError as exc:
            return srv._err(exc, 404)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_chat_abort(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
            sid = str(body.get("session_id") or "")
            return JSONResponse(srv.chat_service.abort(sid))
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except Exception as exc:
            return srv._err(exc, 400)

    async def api_chat_stream(request: Request) -> Response:
        if (denied := srv._check_auth(request, allow_agent=False)) is not None:
            return denied
        try:
            body = await srv._json_body(request)
        except srv._UnsupportedMediaTypeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=415)
        except Exception as exc:
            return srv._err(exc, 400)
        session_id = str(body.get("session_id") or "")
        prompt = str(body.get("prompt") or "")
        scope = body.get("scope") if isinstance(body.get("scope"), dict) else {}
        raw_lang = str(body.get("lang") or request.headers.get("accept-language") or "en")

        async def event_gen():
            async for ev_name, payload in srv.chat_service.stream_turn(session_id, prompt, scope, lang=raw_lang):
                if await request.is_disconnected():
                    srv.chat_service.abort(session_id)
                    break
                yield {"event": ev_name, "data": json.dumps(payload, ensure_ascii=False)}

        return EventSourceResponse(event_gen())

    return [
        Route("/api/chat/health", api_chat_health, methods=["GET"]),
        Route("/api/chat/config", api_chat_config, methods=["POST"]),
        Route("/api/chat/test", api_chat_test, methods=["POST"]),
        Route("/api/chat/sessions", api_chat_sessions, methods=["GET"]),
        Route("/api/chat/sessions/{session_id}", api_chat_session_get, methods=["GET"]),
        Route("/api/chat/sessions/{session_id}", api_chat_session_delete, methods=["DELETE"]),
        Route("/api/chat/abort", api_chat_abort, methods=["POST"]),
        Route("/api/chat/stream", api_chat_stream, methods=["POST"]),
    ]
