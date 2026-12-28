# Stratum Plugins (`plugins/`)

This directory holds **bundled core plugins** (currently `chat-gemini-cli`).
Optional workflow plugins (such as document converters or specialized analyzers) live outside the core repository as user-installable `.zip` packages.

> **Full SDK Reference:** See [docs/plugin-sdk.md](../docs/plugin-sdk.md) for the complete `manifest.json` schema, `PluginContext` API, backend/automation/MCP hooks, and a minimal working example.

## Discovery Paths (Bundled + User)

1. **Bundled plugins** (`source: "bundled"`): `<repo-or-resources>/plugins/` (`STRATUM_PLUGINS_DIR`)
2. **External user plugins** (`source: "user"`):
   - Windows: `%LOCALAPPDATA%\stratum\plugins`
   - macOS / Linux: `~/.local/share/stratum/plugins`
   - Override via `STRATUM_USER_PLUGINS_DIR`

## Installing, Inspecting & Removing External Plugins

- **UI**: **Settings → Plugins → Install Plugin (.zip)**
  - Stratum first runs a dry-run security inspection and displays a consent modal with declared permissions, included `.py` files, entrypoints, and archive SHA-256 before installing.
- **API** (UI master token `STRATUM_TOKEN` required; `STRATUM_AGENT_TOKEN` is denied):
  - `POST /api/plugins/inspect` (`multipart/form-data`, `file` field `.zip`) — dry-run inspection without installing.
  - `POST /api/plugins/install` (`multipart/form-data`, `file` field `.zip`) — validate and install into `USER_PLUGINS_DIR`.
  - `POST /api/plugins/{plugin_id}/toggle` (`{"enabled": true|false}`) — enable or disable.
  - `DELETE /api/plugins/{plugin_id}` (`source: "user"` only) — uninstall.
- Bundled plugins cannot be overwritten or removed by external `.zip` packages.

## Security Notice

Third-party plugin Python modules (`entry.backend`, `entry.mcp`) run directly inside the local host process without OS/WASM sandboxing. Only install `.zip` archives from sources you trust. See [SECURITY.md](../SECURITY.md).

---

## 한국어 안내

이 디렉터리는 **Stratum 코어 번들 플러그인**(`chat-gemini-cli`)을 저장합니다.
- **외부 플러그인 경로**: Windows `%LOCALAPPDATA%\stratum\plugins` / macOS·Linux `~/.local/share/stratum/plugins`
- **설치 전 보안 확인**: 설정 → 플러그인 → `플러그인 설치 (.zip)` 선택 시 `POST /api/plugins/inspect`로 권한·Python 파일 목록·SHA-256 해시를 먼저 검사하고, 사용자가 명시적으로 신뢰 동의한 경우에만 설치됩니다.
- **상세 개발 가이드**: [docs/plugin-sdk.md](../docs/plugin-sdk.md)
- **상태 파일 (Git 분리)**: `<APP_DATA_DIR>/plugin-state.json`
