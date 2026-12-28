# Contributing to Stratum

Thank you for your interest in contributing to Stratum! All contributions — bug reports, documentation improvements, cross-platform verification, plugins, and code PRs — are welcome.

By participating in this project, you agree to abide by our [Code of Conduct](CODE_OF_CONDUCT.md).

## Security Vulnerabilities

Please **do not** report security vulnerabilities through public GitHub issues. Follow the private reporting process in [SECURITY.md](SECURITY.md).

## Prerequisites

- **Node.js** 20+ (22 or 24 recommended)
- **Python** 3.11+
- (Optional) **Git** — used by timeline, Chronicle, and diff features

## Local Development Setup

```bash
# 1. Install frontend dependencies
npm install

# 2. Create a Python virtual environment and install backend dependencies
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
# macOS / Linux
# source .venv/bin/activate
pip install -r requirements.txt ruff

# 3. Start Stratum in development mode (Vite + Electron)
npm run dev
```

On Windows, if `python` points to the Microsoft Store stub, use `py -3 -m venv .venv`. You can also override the interpreter via the `STRATUM_PYTHON` environment variable.

## Verification Checklist

Before opening a pull request, run the full check suite:

```bash
# Frontend and utility script tests (Vitest)
npm test

# Backend tests (unittest; automatically sets STRATUM_DISABLE_DOTENV=1)
npm run test:server

# TypeScript type-check + Vite build + Electron build
npm run build

# Python lint
ruff check server mcp_server plugins
```

## Commit Message Convention

We follow [Conventional Commits](https://www.conventionalcommits.org/):

- `feat:` — new user-facing features
- `fix:` — bug fixes
- `docs:` — documentation-only changes
- `perf:` — performance improvements
- `security:` — security fixes or hardening
- `chore:` — tooling, CI, dependencies, or repository maintenance

## Pull Request Guidelines

- Keep PRs focused on a single logical change whenever possible.
- Update tests and documentation (both `README.md` and `README.en.md` when behavior or setup changes).
- Never commit local `.env` files, personal vault paths, API keys, or runtime data (`runtime.json`, `proposals/`, `*.sqlite`).
- For MCP changes, keep the built-in core tool list in `mcp_server/server.py` synchronized with both READMEs (`server/tests/test_public_hygiene.py` enforces this).

## Plugin Development

See [plugins/README.md](plugins/README.md) for the bundled plugin structure and manifest entry points. External plugins register MCP tools dynamically via `entry.mcp` without modifying core code.
