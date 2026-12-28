# Stratum Plugin SDK

Stratum keeps its core lightweight (editor, live preview, 3D Hebbian graph, Decision Audit Trail, Chronicle, and built-in MCP server) and lets third-party plugins extend routes, inbox processing, background automation, and MCP tools.

> **한국어 요약:** 이 문서는 Stratum 외부 플러그인(`.zip`) 제작을 위한 `manifest.json` 스키마, `PluginContext` API, 백엔드/자동화/MCP 훅, 보안 규칙 및 최소 예제 템플릿을 안내합니다.

---

## 1. Discovery Paths & Directory Layout

Stratum discovers plugins from two directories:

1. **Bundled plugins** (`source: "bundled"`): `<repo-or-resources>/plugins/` (`STRATUM_PLUGINS_DIR`)
2. **User plugins** (`source: "user"`):
   - Windows: `%LOCALAPPDATA%\stratum\plugins`
   - macOS / Linux: `~/.local/share/stratum/plugins`
   - Override: `STRATUM_USER_PLUGINS_DIR`

Bundled plugins cannot be overwritten or removed by external `.zip` installs.

```text
my-plugin/
├── manifest.json       # Required: metadata, permissions, entrypoints, inbox_config
├── worker/
│   └── plugin.py       # Optional: backend HTTP/status/automation hooks (entry.backend)
└── mcp/
    └── tools.py        # Optional: dynamic MCP tool registration (entry.mcp)
```

---

## 2. `manifest.json` Schema

```json
{
  "id": "my-plugin",
  "name": "My Custom Plugin",
  "version": "0.1.0",
  "description": "Processes .txt files dropped into inbox/my-input/.",
  "permissions": ["vault:read", "vault:write", "inbox:process"],
  "contributes": {
    "inbox": ["my-input"],
    "commands": ["my-plugin:run"]
  },
  "entry": {
    "backend": "worker/plugin.py",
    "mcp": "mcp/tools.py"
  },
  "inbox_config": {
    "subdir": "my-input",
    "allowed_extensions": [".txt", ".md"]
  },
  "default_enabled": false
}
```

### Field Reference

| Field | Required | Rules |
| --- | --- | --- |
| `id` | Yes | Lowercase alphanumeric + hyphen (`^[a-z0-9][a-z0-9-]{1,48}$`). **Must match folder name.** |
| `name` | Yes | Non-empty display string. |
| `version` | Yes | Non-empty version string (SemVer recommended). |
| `description` | No | Short summary shown in Settings and the pre-install consent modal. |
| `permissions` | No | Subset of: `vault:read`, `vault:write`, `inbox:process`, `network`, `shell:open`, `ui:panel`, `ui:command`. |
| `contributes` | No | Object with keys from: `inbox`, `ui`, `commands`, `worker`. |
| `entry.backend` | No | Relative path inside plugin folder to a Python module defining backend hooks. No `..`, drive letters, or absolute paths. |
| `entry.mcp` | No | Relative path inside plugin folder to a Python module registering MCP tools. |
| `inbox_config` | No | `{ "subdir": "<id-like>", "allowed_extensions": [".txt", ".pdf"] }`. Used dynamically by `InboxService`, `stratum_bridge`, and the desktop file picker. |
| `default_enabled` | No | Boolean (default `false`). |

---

## 3. `PluginContext` API (`entry.backend`)

Every backend hook receives `ctx: PluginContext`:

| Attribute | Type / Purpose |
| --- | --- |
| `ctx.config` | `server.config` module (`VAULT_ROOT`, `INBOX_DIR`, `resolve_vault_path`, etc.) |
| `ctx.vault_service` | Read/save/list vault notes safely |
| `ctx.rag_bridge` | Schedule incremental search index sync |
| `ctx.graph_bridge` | Invalidate/rebuild 3D graph cache |
| `ctx.inbox_service` | `submit_file`, `list_items`, `get_item`, `update_item`, `scan_plugin_folder` |
| `ctx.plugin_loader` | `require_permission(plugin_id, permission)`, `get_plugin`, `get_inbox_config` |
| `ctx.chat_service` | Chat service registry |
| `ctx.vault_watcher` | `broadcast(event_name, payload)` to connected UI SSE clients |
| `ctx.check_auth(request, allow_agent=...)` | Returns a `401`/`403` `JSONResponse` if unauthorized, else `None` |
| `ctx.json_body(request)` | Async helper to parse JSON request body safely |
| `ctx.err(exc, status_code)` | Standard sanitized JSON error helper |

---

## 4. Backend Hooks (`entry.backend`)

All hooks are optional. Stratum caches loaded modules by file mtime and invalidates on install, toggle, or uninstall.

### `register_routes(ctx) -> list[starlette.routing.Route]`

Registers dynamic HTTP endpoints under `/api/...`. Always call `ctx.check_auth(...)` and `ctx.plugin_loader.require_permission(...)` inside each route handler.

### `get_status_metrics(ctx) -> dict[str, Any]`

Called when `enabled == True` to merge custom metrics into `/api/status`.

### `run_automation_cycle(ctx, cfg, force_immediate, discover_fn, append_event_fn) -> dict[str, int]`

Called by the background `AutomationService` when `enabled == True`.
- `cfg`: Normalized `automation-config.json` dict (use `cfg.get("plugin_settings", {}).get("<plugin-id>", {})` for plugin-specific options).
- `discover_fn(target_dir, allowed_exts, settle_sec, force_immediate) -> list[Path]`: Returns settled non-temp files inside `target_dir`.
- `append_event_fn(kind, target, detail, extra=None) -> dict`: Appends a structured JSONL event to `automation-log.jsonl`.
- Returns a `dict[str, int]` of counters (for example `{"custom_imported": 1, "errors": 0}`). `AutomationService` aggregates all returned counters dynamically into `cycle` and `cycle["plugin_counts"]`.

---

## 5. MCP Tool Hook (`entry.mcp`)

When enabled, `mcp_server/server.py` can load plugins declaring `entry.mcp` and invoke:

```python
def register_mcp_tools(server, bridge) -> None:
    @server.tool()
    def my_custom_tool(query: str) -> str:
        return json.dumps({"ok": True, "query": query}, ensure_ascii=False)
```

---

## 6. Minimal Working Example

`hello-inbox/manifest.json`:

```json
{
  "id": "hello-inbox",
  "name": "Hello Inbox",
  "version": "0.1.0",
  "description": "Minimal example plugin with a ping route and inbox automation hook.",
  "permissions": ["vault:read", "inbox:process"],
  "contributes": { "inbox": ["hello-in"] },
  "entry": { "backend": "worker/plugin.py" },
  "inbox_config": {
    "subdir": "hello-in",
    "allowed_extensions": [".txt"]
  },
  "default_enabled": false
}
```

`hello-inbox/worker/plugin.py`:

```python
from starlette.responses import JSONResponse
from starlette.routing import Route


def register_routes(ctx):
    async def ping(request):
        if (denied := ctx.check_auth(request, allow_agent=False)) is not None:
            return denied
        ctx.plugin_loader.require_permission("hello-inbox", "vault:read")
        return JSONResponse({"ok": True, "plugin": "hello-inbox"})

    return [Route("/api/plugins/hello-inbox/ping", ping, methods=["GET"])]


def run_automation_cycle(ctx, cfg, force_immediate, discover_fn, append_event_fn):
    target_dir = ctx.config.INBOX_DIR.resolve() / "hello-in"
    files = discover_fn(target_dir, (".txt",), float(cfg.get("settle_sec", 2.5)), force_immediate)
    imported = 0
    for fp in files:
        res = ctx.inbox_service.submit_file(str(fp), plugin_id="hello-inbox", copy_to_inbox=False)
        if not res.get("duplicate"):
            imported += 1
            append_event_fn("hello_imported", fp.name, "Queued by hello-inbox")
    return {"hello_imported": imported, "errors": 0}
```

Package it as a `.zip` with `manifest.json` at the root or inside a single top-level folder (`hello-inbox/`), then upload via **Settings → Plugins → Install Plugin (.zip)**.

---

## 7. Security & Trust Rules

- **Host-process execution**: Plugin Python code runs directly inside the local Stratum backend process (no OS/WASM sandbox).
- **Pre-install inspection**: `POST /api/plugins/inspect` (UI token only) validates the archive, lists `.py` files and declared permissions, and computes SHA-256 before installation.
- **Archive limits**: Max `30 MB` `.zip`, `50 MB` uncompressed, `500` entries. Zip-slip (`..`), absolute paths, drive letters, and symlinks are rejected.
- **Auth boundaries**: Always gate plugin routes with `ctx.check_auth(...)` and never bypass `config.resolve_vault_path(...)` or `config.resolve_inbox_path(...)`.
