# Changelog

All notable changes to Stratum will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed
- **macOS lifecycle**: Keep the backend alive on `window-all-closed` on `darwin` and automatically restart it on `activate` if it is no longer running.
- **POSIX shutdown**: Terminate the backend process group (`detached: true` + `process.kill(-pid, 'SIGTERM')`) with single-PID fallback so child workers are cleaned up.
- **OS-aware icons**: Select `assets/icon.png` on macOS/Linux and `assets/icon.ico` on Windows for the desktop window and drag icon.
- **Windows Python discovery**: Probe `py -3` and verify `sys.version_info >= (3, 11)` before falling back to `python` / `python3` in both `scripts/run-python.mjs` and `electron/main.ts`, avoiding the Windows Store alias stub (exit `9009`).

### Added
- **Multi-vault isolation & switcher**: Isolate per-vault state (`cache/vault_index.sqlite`, `proposals/`, `audit/proposals/`, `recovery/`, `chat/`, `inbox/`, `inbox-index.json`, `handoff/`, `automation-config.json`, `automation-log.jsonl`) under `APP_DATA_DIR/vaults/<vault-id>/` with one-time non-destructive legacy migration, plus Electron Recent Vaults one-click switching (`stratum:list-recent-vaults`, `stratum:switch-vault`).
- **Universal LLM chat providers**: Replaced single-plugin CLI coupling with a multi-provider registry (`rag-fallback`, `ollama`, `openai-compatible`, `anthropic`, and expanded CLI support for `gemini`, `agy`, `claude`, `codex`) featuring `POST /api/chat/test`, masked API key storage (`0o600`), and Settings UI configuration.
- **Machine-readable API error codes**: Added `error_code` (`NOT_FOUND`, `FORBIDDEN`, `CONFLICT`, `ALREADY_EXISTS`, `INVALID_REQUEST`) to expected backend error responses while keeping unexpected HTTP 500 bodies redacted.
- Cross-platform GitHub Actions CI workflow (`.github/workflows/ci.yml`) covering Ubuntu, Windows, macOS, and Python 3.12.
- `pyproject.toml` with Ruff configuration and cleaned up existing unused imports/variables across `server/`, `mcp_server/`, and tests.
- Vitest unit tests for cross-platform Python resolution (`scripts/run-python.test.mjs`).
- Hygiene regression test verifying that the README MCP core tool list matches `@server.tool()` definitions in `mcp_server/server.py`.
- Open-source governance files: `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `CHANGELOG.md`, GitHub issue templates, and pull request template.

### Changed
- **Complete KO/EN i18n**: Localized Electron dialogs/errors (`stratum:set-locale`), AI chat prompts and RAG fallback output (`Accept-Language` / `lang`), Settings and AI Chat UI strings, and backend validation messages.
- Synchronized `README.md` and `README.en.md` to document the **11 built-in core MCP tools** separately from dynamically registered plugin tools (`handoff_*`, `exam_analyze`, `office_convert`, etc.), and added CI badges and contributing links.

## [0.2.0-beta] - 2026-12

### Added
- **Hebbian weighted 3D knowledge graph (`Schema v3`)**: Combines semantic similarity, structural density, and co-access history with GPU Bézier ribbon edges and adaptive auto-range rendering.
- **Zero-Model 4-Signal RRF semantic search**: Built-in SQLite `FTS5` + local `LSA` + graph/Hebbian ranking with zero external model downloads.
- **Localized onboarding**: Welcome guide, exact MCP config snippet generation, AI setup prompts, and one-click `setup.bat` / `start.bat` / `setup.sh` / `start.sh` scripts.
- **Portability & hygiene**: Standard-library `.env` loader (`STRATUM_DISABLE_DOTENV=1` for tests), unified OS app data paths, cross-platform `scripts/run-python.mjs`, and hygiene tests.

### Security
- Remediated security audit findings, split UI master token (`STRATUM_TOKEN`) from restricted agent token (`STRATUM_AGENT_TOKEN`), enforced scoped expiring tickets for SSE/raw routes, allowed trusted app origin on cross-site `Sec-Fetch-Site` requests, added `SECURITY.md`, and hardened `.gitignore`.

## [0.1.0-beta] - 2026-12

### Added
- Initial public beta of Stratum with Markdown editor, live preview (GFM / KaTeX / Mermaid), 3D time-axis knowledge graph, Decision Audit Trail (3-way diff), Decision Chronicle, and automation worker.
- Dynamic vault category discovery replacing hardcoded folders.
- Drag-and-drop tab reordering and cross-pane moves with unified equal-width tab sizing.
- Reorganized 4-tab Settings modal with full KO/EN labels.
- Instant hiding of disabled plugin UI tabs and commands.
- Windows verification status badges and 3D graph screenshot in both READMEs.
