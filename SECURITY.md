# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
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
