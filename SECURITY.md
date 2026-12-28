# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| `0.3.x` / `0.4.x` | Yes |
| `0.2.x-beta` | Yes |
| `< 0.2.0-beta` | No |

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub issues.

Instead, report them privately using GitHub Private Vulnerability Reporting / Security Advisories:

- [Open a private security advisory](https://github.com/jjunsseo0219/stratum/security/advisories/new)

Include, where possible:
- A concise description of the vulnerability and affected file/endpoint.
- Steps or minimal conditions required to reproduce the issue.
- Potential impact (e.g., local file disclosure, privilege escalation, XSS, command execution).

## Security Architecture Summary

Stratum is designed as a **local-first** workspace with defense-in-depth boundaries:

- **Localhost-only binding**: Both the Starlette backend (`uvicorn`) and Vite dev server bind strictly to `127.0.0.1`.
- **Electron renderer isolation**: `BrowserWindow` runs with `contextIsolation: true`, `nodeIntegration: false`, and `sandbox: true`.
- **Split authentication tokens**:
  - `STRATUM_TOKEN` (UI master token) is held exclusively in memory between Electron main and renderer IPC and sent via `X-Stratum-Token`.
  - `STRATUM_AGENT_TOKEN` (restricted agent/MCP scope) is the only token written to `runtime.json` (with owner-only file permissions where supported) and cannot invoke privileged UI-only actions.
- **Short-lived scoped tickets**: SSE event streams and `/api/files/raw` requests use HMAC-signed, expiring, single-scope tickets (`events` / `raw`) rather than exposing the master token in URL query strings.
- **Explicit no-auth warning**: `STRATUM_ALLOW_NO_AUTH=1` is intended strictly for isolated local standalone web development (`dev:server` + `dev:web`). Electron always overrides this to `0` when spawning its managed backend.

## Third-Party Plugin Trust Model

Stratum supports user-installed `.zip` plugins loaded from `USER_PLUGINS_DIR` (`%LOCALAPPDATA%\stratum\plugins` on Windows, `~/.local/share/stratum/plugins` on macOS/Linux).

> **Important trust boundary:** Backend plugin modules declared via `entry.backend` (and MCP modules via `entry.mcp`) are imported and executed directly **inside the local Python host process** via `importlib`. They are **not** isolated by an OS container or WASM sandbox.

To reduce accidental risk before code execution:
- **Dry-run pre-install inspection (`POST /api/plugins/inspect`)**: Parses `manifest.json`, checks archive limits, lists all included `.py` files and entrypoints, and computes the archive SHA-256 without modifying `USER_PLUGINS_DIR`.
- **Explicit consent modal in UI**: Settings requires the user to review requested permissions, Python file list, and the SHA-256 digest and explicitly acknowledge the host-process execution warning before calling `POST /api/plugins/install`.
- **Archive & management safeguards**:
  - Rejects zip-slip (`..`), absolute/drive-letter paths, and symlinks.
  - Enforces upload/extraction limits (`30 MB` compressed `.zip`, `50 MB` uncompressed total, `500` entries).
  - Prevents external plugins from overwriting or uninstalling bundled plugins.
  - Plugin inspect, install, toggle, and uninstall endpoints strictly require the UI master token (`STRATUM_TOKEN`); `STRATUM_AGENT_TOKEN` is denied (`403`).
- Only install third-party plugins from authors and repositories you trust, and inspect their source before enabling them.
