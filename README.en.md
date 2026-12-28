# Stratum

![Version](https://img.shields.io/badge/version-v0.2.0--beta-e09145)
[![CI](https://github.com/jjunsseo0219/stratum/actions/workflows/ci.yml/badge.svg)](https://github.com/jjunsseo0219/stratum/actions/workflows/ci.yml)
![Platform](https://img.shields.io/badge/platform-Windows%20verified%20%7C%20macOS%2FLinux%20untested-78716c)
![License](https://img.shields.io/badge/license-MIT-4ca87b)

English | [한국어](README.md)

**A local-first Markdown wiki workspace built for human + AI agent collaboration** (Electron + React + Starlette + Three.js).

Every piece of state — notes, AI edit proposals, handoff cards, chat logs, and automation logs — stays in **plain files (Markdown / YAML / JSON / JSONL)** with no database lock-in. Instead of letting AI silently overwrite your notes, Stratum separates **AI proposals → your edits → decision audit trail**.

![Stratum Unified 3D Time-Axis Knowledge Graph](assets/stratum-3d-graph.jpg)

---

## Key Features

- **Markdown Editor & Vault Workspace**: CodeMirror 6 editor with live preview (GFM / KaTeX / Mermaid), wikilinks (`[[...]]`), backlinks, split panes, page preview popover, 4 accent palettes, and built-in **English / Korean UI toggle** (auto-detected from system locale).
- **Unified 3D Knowledge Graph & Hebbian Synapses**:
  - Off-main-thread `d3-force` Web Worker physics, flat matte GLSL impostor nodes scaled by degree, and a single HiDPI 2D Canvas label overlay.
  - **Hebbian Weighted Graph (`Schema v3`)**: Combines semantic similarity, structural density, and co-access history to score note-to-note synapse strength.
  - **GPU Bézier Ribbon Edges**: Adaptive auto-range normalization keeps weak background links subtle while highlighting core connections clearly.
- **Zero-Model Built-in Semantic Search (4-Signal RRF)**:
  - Runs locally with **0 MB extra model downloads**, combining SQLite `FTS5`, local `LSA`, and graph/Hebbian signals.
  - 400-note benchmark: Recall@5 **86.7%**, P50 **8.74 ms**, MRR@10 **0.658**.
- **AI Proposals & Decision Audit Trail**:
  - AI agents submit edit proposals as `proposals/*.json` instead of silently overwriting files.
  - Review proposals side-by-side, edit before accepting, or reject with a decision note.
  - Keeps 3-way diffs (`Base → AI`, `AI → Final`, `Base → Final`) plus `decided_by`, `decided_at`, and `note` inside the note timeline and Chronicle.
- **Zero-Maintenance Automation Worker (`AutomationService`)**: Background `inbox/{exam,office}` watcher with settle debounce, error isolation, and a deterministic low-risk auto-approval gate.
- **Decision Chronicle**: Aggregates changelogs, `_LOG.md`, `past/*.md`, Git commits, and `proposal_audit` records into monthly interest shifts and one-click retrospective reports.
- **Bundled Plugins** (`plugins/`):
  - `chat-gemini-cli`: Local AI chat panel with inline `[1]` citations and `@` mentions (`rag-fallback` included).
- **External Official Plugins (split into `stratum-plugins`)**:
  - `exam-analyzer`: PDF extraction, grayscale compression, and draft note generation (`review needed`).
  - `office-converter`: `.hwpx` / `.hwp` / `.docx` / `.pptx` / `.xlsx` / `.csv` → `.md` conversion.
  - `pickle-handoff`: 5-column multi-agent handoff Kanban board backed by plain Markdown cards.
  - Install or remove them via Settings → **Plugins** → **Install Plugin (.zip)** or `STRATUM_USER_PLUGINS_DIR` (`%LOCALAPPDATA%/stratum/plugins`).

---

## Requirements

- **OS**: **Verified on Windows** (`macOS` / `Linux` are currently untested — issue reports and PRs welcome)
- **Node.js** 20+ (22/24 recommended)
- **Python** 3.11+
- (Optional) **Git** — used for note timeline, Chronicle, and direct-edit diff tracking.

---

## Quick Start

### 1. One-Prompt Setup with Your AI (Claude Code / Cursor / Antigravity)

Paste the prompt below into your AI agent to clone, install, and register the MCP server in one step:

```text
Install https://github.com/jjunsseo0219/stratum on this machine and safely connect its MCP server.
1. Clone the repository into the current folder (or the path I specify) and run the setup script for my OS (Windows: setup.bat, macOS/Linux: ./setup.sh).
2. Locate my active MCP config file (Claude Desktop / Cursor / Antigravity, etc.), back it up as `.bak`, and merge only the `stratum` entry while keeping existing servers intact (using absolute paths for the `.venv` Python executable, `mcp_server/server.py`, and `STRATUM_VAULT`).
3. Let me know how to launch the app and whether I need to restart my MCP client.
```

### 2. One-Click Setup & Launch (Recommended)

1. Download the repository (`git clone` or GitHub **Code → Download ZIP** and extract).
2. Make sure **Node.js 20+** and **Python 3.11+** are installed (on Windows, check *Add Python to PATH*).
3. Run the script for your OS:
   - **Windows**: Double-click `setup.bat` (once) → double-click `start.bat` to launch.
   - **macOS / Linux**:
     ```bash
     chmod +x setup.sh start.sh
     ./setup.sh   # once
     ./start.sh   # launch
     ```

### 3. Manual Setup & Development Mode

```bash
# 1. Install frontend dependencies
npm install

# 2. Create a Python venv and install backend dependencies
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
# macOS / Linux
# source .venv/bin/activate
pip install -r requirements.txt

# 3. Optional environment configuration (`.env` is auto-loaded at startup)
cp .env.example .env

# 4. Build and launch Stratum (Electron)
npm start

# Or run in dev mode (Vite + Electron hot reload)
npm run dev
```

You can also run backend and web frontend separately:

> **Security notice (local-only):** The backend generates a random `STRATUM_TOKEN` by default. To connect directly from `dev:web` without Electron, set `STRATUM_ALLOW_NO_AUTH=1` **only in trusted local development**. (Electron always overrides this to `0` and enforces token auth.)

```bash
# Terminal 1 (macOS / Linux)
STRATUM_ALLOW_NO_AUTH=1 npm run dev:server
# Terminal 1 (Windows PowerShell)
# $env:STRATUM_ALLOW_NO_AUTH="1"; npm run dev:server

# Terminal 2
npm run dev:web
```

---

## Environment Variables

All paths and security settings can be overridden via OS environment variables or a `.env` file in the repository root (auto-loaded at startup; OS environment variables always take precedence). See [.env.example](.env.example) for the full list.

| Variable | Description | Default |
| --- | --- | --- |
| `STRATUM_VAULT` | Path to your Markdown vault | `~/stratum-vault` |
| `STRATUM_PYTHON` | Python executable used by Electron and npm scripts | Auto-detected `.venv`, then `python`/`python3` |
| `STRATUM_APP_DATA_DIR` | Recovery, proposals, chat, and automation logs | `%LOCALAPPDATA%/stratum` (Windows) / `~/.local/share/stratum` (macOS/Linux) |
| `STRATUM_TOKEN` | UI master auth token for HTTP/SSE API | Auto-generated (Electron / standalone) |
| `STRATUM_AGENT_TOKEN` | Restricted agent/MCP token written to `runtime.json` | Auto-generated (Electron / standalone) |
| `STRATUM_ALLOW_NO_AUTH` | Set to `1` for local standalone web dev only (always `0` in Electron) | `0` |
| `STRATUM_ALLOWED_ORIGINS` | Comma-separated extra allowed CORS origins | Empty (localhost defaults only) |
| `STRATUM_INBOX_DIR` | Watched `inbox` directory for automation | `<APP_DATA_DIR>/inbox` |
| `STRATUM_HANDOFF_DIR` | Handoff Kanban card directory | `<APP_DATA_DIR>/handoff` |
| `STRATUM_PROPOSALS_BACKUP_DIR` | Audit backup mirror for `proposals/*.json` | `<APP_DATA_DIR>/audit/proposals` |
| `STRATUM_LOG_DIR` | Optional external local RAG (`rag_engine.py`) directory | `~/.stratum/rag` |
| `STRATUM_USE_RAG` | Set to `1` to enable external local RAG DB | `0` |
| `STRATUM_AUTOMATION_WORKER` | Set to `0` to disable background worker | `1` |
| `STRATUM_USER_PLUGINS_DIR` | External (user-installed) plugins directory | `<APP_DATA_DIR>/plugins` |
| `STRATUM_EXAM_CATEGORY` | Override output category folder for `exam-analyzer` | Auto-detected / default |
| `STRATUM_SOFFICE_EXE` | Override LibreOffice executable path for `office-converter` | Auto-detected |
| `STRATUM_DISABLE_DOTENV` | Set to `1` to disable automatic `.env` loading | `0` |

---

## Project Structure

```text
stratum/
├── electron/         # Electron main/preload process & runtime.json bridge
├── mcp_server/       # Bundled stdio MCP server (server.py) & bridge (stratum_bridge.py)
├── scripts/          # Cross-platform Python runner (run-python.mjs)
├── src/              # React 19 + TypeScript + Vite frontend
│   ├── api/          # client.ts (HTTP/SSE + X-Stratum-Token) / desktop.ts (IPC boundary)
│   ├── components/   # Editor, 3D Graph, Kanban, Chronicle, Proposal Review Modal
│   ├── i18n/         # Zero-dependency KO/EN locale context
│   └── state/        # Workspace state store
├── server/           # Starlette backend, Zero-Model search/Hebbian graph, automation worker, audit trail, chronicle
│   └── tests/        # Isolated unittest suite
├── plugins/          # manifest.json-based bundled plugins
└── docs/             # Architecture & contract docs
```

---

## MCP Server Setup (Claude Code / Cursor / Antigravity)

Stratum ships a standalone stdio MCP server at [mcp_server/server.py](mcp_server/server.py) with **11 built-in core tools** (`search_wiki`, `read_wiki_note`, `open_note`, `propose_edit`, `list_pending_reviews`, `inbox_submit`, `automation_status`, `automation_run_now`, `vault_lint`, `vault_chronicle`, `generate_chronicle_report`). It works even when the Stratum UI is closed (graceful file-mode fallback).

Plugin-specific tools (`handoff_*`, `exam_analyze`, `office_convert`, etc.) are dynamically registered when the corresponding external plugins are installed and enabled.

Add this to your MCP client config:

```json
{
  "mcpServers": {
    "stratum": {
      "command": "python",
      "args": ["/path/to/stratum/mcp_server/server.py"],
      "env": {
        "STRATUM_VAULT": "/path/to/your/markdown-vault"
      }
    }
  }
}
```

---

## Testing

```bash
# Frontend unit tests (Vitest)
npm test

# Backend unit tests (unittest — auto-detects .venv / python / python3)
npm run test:server

# Type-check + production build (TypeScript + Vite + Electron)
npm run build
```

`mcp_server/stratum_bridge.py` is bundled in this repository, and `npm run test:server` sets `STRATUM_DISABLE_DOTENV=1` so local `.env` files do not leak into automated tests.

---

## Contributing

Bug reports, feature ideas, documentation updates, and pull requests are welcome.

- Development setup and PR guidelines: [CONTRIBUTING.md](CONTRIBUTING.md)
- Code of conduct: [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
- Release notes and changelog: [CHANGELOG.md](CHANGELOG.md)
- Reporting security issues: [SECURITY.md](SECURITY.md)

---

## License

[MIT License](LICENSE)
