"""Onboarding helpers: locale-aware welcome setup note & exact MCP snippet builder."""

from __future__ import annotations

import json
import locale
import os
import sys
from pathlib import Path
from typing import Any

from . import config


def detect_system_lang(override: str | None = None) -> str:
    """Detect preferred onboarding language ('ko' or 'en')."""
    raw = (override or os.environ.get("STRATUM_LANG") or "").strip().lower()
    if raw.startswith("ko"):
        return "ko"
    if raw.startswith("en"):
        return "en"

    # Windows UI language (works reliably even when LANG env var is unset)
    if os.name == "nt":
        try:
            import ctypes

            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            primary = lang_id & 0x3FF
            if primary == 0x12:  # LANG_KOREAN
                return "ko"
            return "en"
        except Exception:
            pass

    for env_key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = (os.environ.get(env_key) or "").strip().lower()
        if val.startswith("ko"):
            return "ko"
        if val.startswith("en"):
            return "en"

    try:
        loc = (locale.getlocale()[0] or "").strip().lower()
        if loc.startswith("ko"):
            return "ko"
    except Exception:
        pass
    return "en"


def _quote_arg(value: str) -> str:
    if any(ch in value for ch in (" ", "\t", '"')):
        escaped = value.replace('"', '\\"')
        return f'"{escaped}"'
    return value


def build_mcp_snippet(
    *,
    vault_root: Path | None = None,
    python_exe: str | None = None,
    server_script: Path | None = None,
    lang: str | None = None,
) -> dict[str, Any]:
    """Build a ready-to-paste MCP configuration with real absolute paths."""
    resolved_vault = str((vault_root or config.VAULT_ROOT).resolve())
    raw_py = python_exe or os.environ.get("STRATUM_PYTHON_EXE") or sys.executable
    py_path = Path(raw_py)
    if py_path.exists() or os.sep in raw_py or "/" in raw_py:
        resolved_python = str(py_path.resolve())
    else:
        resolved_python = raw_py
    resolved_script = str((server_script or (config.PROJECT_ROOT / "mcp_server" / "server.py")).resolve())
    resolved_lang = detect_system_lang(lang)

    mcp_config = {
        "mcpServers": {
            "stratum": {
                "command": resolved_python,
                "args": [resolved_script],
                "env": {
                    "STRATUM_VAULT": resolved_vault,
                },
            }
        }
    }
    snippet_json = json.dumps(mcp_config, ensure_ascii=False, indent=2)
    claude_cli = (
        f"claude mcp add stratum "
        f"-e STRATUM_VAULT={_quote_arg(resolved_vault)} "
        f"-- {_quote_arg(resolved_python)} {_quote_arg(resolved_script)}"
    )
    if resolved_lang == "ko":
        ai_prompt = (
            "이 PC에 Stratum 로컬 위키 MCP 서버를 안전하게 등록하고 연결을 확인해 줘.\n"
            "1. 현재 사용 중인 MCP 설정 파일(Claude Desktop / Cursor / Antigravity 등)을 찾고, 수정 전 기존 파일을 `.bak`으로 백업해.\n"
            "2. 기존 설정은 지우지 말고 아래 `stratum` 항목만 `mcpServers`에 병합해:\n\n"
            f"```json\n{snippet_json}\n```\n\n"
            "3. 등록이 끝나면 재시작이 필요한지 알려주고, 연결 후 `search_wiki` 또는 `read_wiki_note`로 시작하기 문서를 읽어 정상 동작을 확인해 줘."
        )
    else:
        ai_prompt = (
            "Please safely register the Stratum local wiki MCP server on this machine and verify the connection.\n"
            "1. Locate the active MCP config file (Claude Desktop / Cursor / Antigravity, etc.) and back it up as `.bak` before editing.\n"
            "2. Preserve existing servers and merge only the `stratum` entry below into `mcpServers`:\n\n"
            f"```json\n{snippet_json}\n```\n\n"
            "3. Let me know if a restart is needed, then verify the connection by reading the Getting Started note with `search_wiki` or `read_wiki_note`."
        )
    return {
        "lang": resolved_lang,
        "command": resolved_python,
        "script": resolved_script,
        "vault_root": resolved_vault,
        "config": mcp_config,
        "json": snippet_json,
        "claude_cli": claude_cli,
        "ai_prompt": ai_prompt,
    }


def render_welcome_note(lang: str, mcp_info: dict[str, Any]) -> tuple[str, str]:
    """Return (filename, markdown_content) localized to 'ko' or 'en'."""
    json_block = str(mcp_info["json"])
    claude_cli = str(mcp_info["claude_cli"])
    ai_prompt = str(mcp_info["ai_prompt"])
    vault_root = str(mcp_info["vault_root"])

    if lang == "ko":
        filename = "00_시작하기 (Stratum 설정 가이드).md"
        content = f"""---
title: "Stratum 시작하기 (설정 가이드)"
category: "일반"
tags:
  - stratum
  - guide
  - mcp
---

# Stratum에 오신 것을 환영합니다

Stratum은 **사람과 AI 에이전트가 함께 쓰는 로컬 마크다운 위키**입니다. 모든 노트는 이 폴더 안의 일반 `.md` 파일로 저장됩니다.

- **현재 위키 폴더:** `{vault_root}`
- **AI 안전 원칙:** AI는 노트를 몰래 덮어쓰지 않고 **변경 제안(`proposals/`)** 으로 제출합니다. 사용자가 직접 비교·편집한 뒤 승인할 때만 반영됩니다.
- **이 문서는 자유롭게 수정하거나 삭제해도 됩니다.** (삭제해도 다시 생성되지 않습니다.)

---

## 1. AI(MCP) 연결하기

아래 설정은 **현재 PC의 실제 실행 경로가 자동으로 채워져 있습니다.**
Claude Desktop · Cursor · Antigravity 등의 MCP 설정 파일에 그대로 붙여 넣으면 경로 수정 없이 바로 연결됩니다.

```json
{json_block}
```

**Claude Code 터미널 한 줄 등록:**

```bash
{claude_cli}
```

> 언제든지 앱 우측 하단 **설정(⚙️) → MCP** 탭에서 이 설정을 다시 복사할 수 있습니다.

**AI에게 맡겨서 자동 세팅하기 (복붙용 프롬프트):**

아래 문장을 그대로 복사해서 Claude Code · Cursor · Antigravity 채팅에 붙여 넣으면 AI가 알아서 등록하고 연결까지 확인해 줍니다.

````text
{ai_prompt}
````

---

## 2. 첫 설정 체크리스트

- [ ] 다른 위키 폴더를 쓰고 싶다면 좌측 탐색기의 **폴더 열기/선택** 버튼으로 볼트 위치를 바꾸세요.
- [ ] 위 MCP JSON을 사용 중인 AI 클라이언트에 붙여 넣고 한 번 재시작하세요.
- [ ] AI에게 *"내 위키에서 시작하기 문서 읽어줘"* 라고 말해 연결을 확인해 보세요.
- [ ] 노트를 2~3개 작성한 뒤 **3D 그래프**를 열어 연결 구조를 확인해 보세요.

---

## 3. 자주 쓰는 단축키

| 단축키 | 기능 |
| --- | --- |
| `Ctrl+P` | 명령어 팔레트 열기 |
| `Ctrl+O` | 노트 빠른 전환 |
| `[[노트이름]]` | 위키링크 연결 (Ctrl+클릭으로 이동) |
| `Ctrl+B` / `Ctrl+I` | 굵게 / 기울임 |

즐거운 지식 정리 되세요!
"""
        return filename, content

    filename = "00_Getting_Started (Stratum Setup Guide).md"
    content = f"""---
title: "Getting Started with Stratum"
category: "General"
tags:
  - stratum
  - guide
  - mcp
---

# Welcome to Stratum

Stratum is a **local-first Markdown wiki built for human + AI agent collaboration**. Every note lives as a plain `.md` file inside this folder.

- **Current Vault Folder:** `{vault_root}`
- **AI Safety Principle:** AI agents do not silently overwrite your notes — they submit **edit proposals (`proposals/`)** for you to review, edit, and approve.
- **Feel free to edit or delete this note.** (Once deleted, it will not be recreated.)

---

## 1. Connect Your AI Client (MCP)

The configuration below is **auto-filled with the exact absolute paths on this machine**.
Paste it into Claude Desktop, Cursor, Antigravity, or any MCP-compatible client with no path edits required.

```json
{json_block}
```

**One-line setup for Claude Code:**

```bash
{claude_cli}
```

> You can copy this snippet again anytime from **Settings (⚙️) → MCP**.

**Let your AI set it up automatically (copy-paste prompt):**

Paste the prompt below into Claude Code, Cursor, or Antigravity to have your AI register and verify the connection for you.

````text
{ai_prompt}
````

---

## 2. Quick Setup Checklist

- [ ] To use an existing Markdown folder, click the **Pick Vault Folder** button in the left explorer.
- [ ] Paste the MCP JSON above into your AI client and restart it once.
- [ ] Ask your AI: *"Read my Getting Started note in Stratum"* to confirm the connection.
- [ ] Create 2–3 notes and open the **3D Graph** to explore how they connect.

---

## 3. Handy Shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+P` | Open Command Palette |
| `Ctrl+O` | Quick Switcher |
| `[[Note Title]]` | Create a wikilink (Ctrl+Click to jump) |
| `Ctrl+B` / `Ctrl+I` | Bold / Italic |

Happy knowledge building!
"""
    return filename, content


def _has_any_markdown(vault_root: Path) -> bool:
    skip_dirs = set(config.SKIP_DIRS)
    for root, dirs, files in os.walk(vault_root):
        dirs[:] = [d for d in dirs if d not in skip_dirs and not d.startswith(".")]
        for name in files:
            if name.startswith("."):
                continue
            if name.lower().endswith(".md"):
                return True
    return False


def _load_seeded_vaults(marker_file: Path) -> list[str]:
    try:
        if not marker_file.exists():
            return []
        data = json.loads(marker_file.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("vaults"), list):
            return [str(v) for v in data["vaults"]]
    except Exception:
        pass
    return []


def _record_seeded_vault(marker_file: Path, vault_key: str) -> None:
    try:
        vaults = _load_seeded_vaults(marker_file)
        if vault_key not in vaults:
            vaults.append(vault_key)
        marker_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = marker_file.with_suffix(".tmp_stratum")
        tmp.write_text(json.dumps({"vaults": vaults}, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, marker_file)
    except Exception:
        pass


def seed_welcome_note_if_empty(
    *,
    vault_root: Path | None = None,
    marker_file: Path | None = None,
    lang: str | None = None,
) -> str | None:
    """Create a localized setup guide note only when opening a brand-new empty vault."""
    if os.environ.get("STRATUM_DISABLE_WELCOME_SEED", "").strip() == "1":
        return None

    target_vault = (vault_root or config.VAULT_ROOT).resolve()
    target_marker = marker_file or (config.APP_DATA_DIR / "welcome-seeded.json")
    vault_key = str(target_vault)

    if vault_key in _load_seeded_vaults(target_marker):
        return None

    target_vault.mkdir(parents=True, exist_ok=True)
    if _has_any_markdown(target_vault):
        # Existing vault: record as seen and never inject a welcome file.
        _record_seeded_vault(target_marker, vault_key)
        return None

    resolved_lang = detect_system_lang(lang)
    mcp_info = build_mcp_snippet(vault_root=target_vault, lang=resolved_lang)
    filename, content = render_welcome_note(resolved_lang, mcp_info)
    dest = target_vault / filename
    if not dest.exists():
        dest.write_text(content, encoding="utf-8")
    _record_seeded_vault(target_marker, vault_key)
    return filename
