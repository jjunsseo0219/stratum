"""Dynamic backend plugin runtime for Stratum."""

from __future__ import annotations

import importlib.util
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Match, Route

logger = logging.getLogger("stratum.plugin_runtime")

AUTOMATION_COUNTER_KEYS = (
    "exams_submitted",
    "exams_analyzed",
    "exams_auto_approved",
    "office_submitted",
    "office_converted",
    "errors",
)


@dataclass(frozen=True)
class PluginContext:
    """Services and helpers passed to plugin backend entrypoints."""

    config: Any
    vault_service: Any
    rag_bridge: Any
    graph_bridge: Any
    inbox_service: Any
    plugin_loader: Any
    chat_service: Any
    vault_watcher: Any
    check_auth: Callable[..., JSONResponse | None]
    json_body: Callable[[Request], Any]
    err: Callable[[Exception, int], JSONResponse]


class PluginRuntime:
    """Loads plugin backend modules declared via manifest entry.backend and dispatches hooks."""

    def __init__(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self._lock = threading.Lock()
        self._module_cache: dict[str, tuple[str, int, Any]] = {}
        self._routes_cache: list[Route] | None = None

    def invalidate(self) -> None:
        with self._lock:
            self._module_cache.clear()
            self._routes_cache = None

    def _resolve_backend_file(self, plugin: dict[str, Any]) -> Path | None:
        if not plugin.get("valid"):
            return None
        entry = plugin.get("entry")
        if not isinstance(entry, dict):
            return None
        rel = str(entry.get("backend") or "").strip()
        if not rel:
            return None
        raw_dir = str(plugin.get("plugin_dir") or "").strip()
        if not raw_dir:
            return None
        plugin_dir = Path(raw_dir).resolve()
        candidate = (plugin_dir / rel).resolve()
        try:
            candidate.relative_to(plugin_dir)
        except ValueError:
            logger.warning("Rejected plugin backend path outside plugin dir: %s", candidate)
            return None
        if not candidate.is_file():
            return None
        return candidate

    def _load_backend_module(self, plugin: dict[str, Any]) -> Any | None:
        plugin_id = str(plugin.get("id") or "")
        backend_file = self._resolve_backend_file(plugin)
        if backend_file is None:
            return None
        try:
            mtime_ns = backend_file.stat().st_mtime_ns
        except OSError:
            return None

        backend_str = str(backend_file)
        with self._lock:
            cached = self._module_cache.get(plugin_id)
            if cached is not None and cached[0] == backend_str and cached[1] == mtime_ns:
                return cached[2]

        mod_name = f"stratum_plugin_backend_{plugin_id.replace('-', '_')}"
        spec = importlib.util.spec_from_file_location(mod_name, backend_str)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except Exception as exc:
            logger.warning("Failed to load plugin backend '%s': %s", plugin_id, exc)
            return None

        with self._lock:
            self._module_cache[plugin_id] = (backend_str, mtime_ns, mod)
            self._routes_cache = None
        return mod

    def _iter_loaded_plugins(self, *, enabled_only: bool = False) -> list[tuple[dict[str, Any], Any]]:
        out: list[tuple[dict[str, Any], Any]] = []
        for plugin in self.ctx.plugin_loader.list_plugins():
            if not plugin.get("valid"):
                continue
            if enabled_only and not plugin.get("enabled"):
                continue
            mod = self._load_backend_module(plugin)
            if mod is not None:
                out.append((plugin, mod))
        return out

    def get_dynamic_routes(self) -> list[Route]:
        with self._lock:
            if self._routes_cache is not None:
                return list(self._routes_cache)

        plugins = self._iter_loaded_plugins(enabled_only=False)
        routes: list[Route] = []
        for plugin, mod in plugins:
            register_fn = getattr(mod, "register_routes", None)
            if not callable(register_fn):
                continue
            try:
                registered = register_fn(self.ctx) or []
            except Exception as exc:
                logger.warning("register_routes failed for plugin '%s': %s", plugin.get("id"), exc)
                continue
            for item in registered:
                if isinstance(item, Route):
                    routes.append(item)

        with self._lock:
            self._routes_cache = routes
        return list(routes)

    async def dispatch_request(self, request: Request) -> Response:
        routes = self.get_dynamic_routes()
        partial_match = False
        for route in routes:
            match, child_scope = route.matches(request.scope)
            if match == Match.FULL:
                if "path_params" in child_scope:
                    merged_params = dict(request.scope.get("path_params") or {})
                    merged_params.update(child_scope["path_params"])
                    request.scope["path_params"] = merged_params
                return await route.endpoint(request)
            if match == Match.PARTIAL:
                partial_match = True
        if partial_match:
            return JSONResponse({"error": "Method Not Allowed"}, status_code=405)
        return JSONResponse({"error": "Not found"}, status_code=404)

    def collect_status_metrics(self) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for plugin, mod in self._iter_loaded_plugins(enabled_only=True):
            metrics_fn = getattr(mod, "get_status_metrics", None)
            if not callable(metrics_fn):
                continue
            try:
                data = metrics_fn(self.ctx)
                if isinstance(data, dict):
                    merged.update(data)
            except Exception as exc:
                logger.warning("get_status_metrics failed for plugin '%s': %s", plugin.get("id"), exc)
        return merged

    def run_inbox_automation(
        self,
        cfg: dict[str, Any],
        force_immediate: bool,
        discover_fn: Callable[[Path, tuple[str, ...], float, bool], list[Path]],
        append_event_fn: Callable[..., dict[str, Any]],
    ) -> dict[str, int]:
        totals: dict[str, int] = {k: 0 for k in AUTOMATION_COUNTER_KEYS}
        for plugin, mod in self._iter_loaded_plugins(enabled_only=True):
            run_fn = getattr(mod, "run_automation_cycle", None)
            if not callable(run_fn):
                continue
            try:
                delta = run_fn(self.ctx, cfg, force_immediate, discover_fn, append_event_fn)
            except Exception as exc:
                totals["errors"] += 1
                pid = str(plugin.get("id") or "plugin")
                logger.warning("run_automation_cycle failed for plugin '%s': %s", pid, exc)
                try:
                    ev = append_event_fn("error", pid, f"플러그인 자동화 실패: {exc}")
                    self.ctx.vault_watcher.broadcast("automation_event", ev)
                except Exception:
                    pass
                continue
            if isinstance(delta, dict):
                for key in AUTOMATION_COUNTER_KEYS:
                    if key in delta:
                        try:
                            totals[key] += int(delta[key] or 0)
                        except (TypeError, ValueError):
                            pass
        return totals
