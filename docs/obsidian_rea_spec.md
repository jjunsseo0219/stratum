# Obsidian 1.13.7 Clean-Room Specification (`rea` Analysis)

> Extracted cleanly using `rea` (`open_binary` + `extract_artifact` with `integrity_policy=record-and-continue` on `app.asar` & `obsidian.asar`, SHA-256 `a52a7daf1e2460bae03de80f2816604bd16a56cd374fbe5ce8d1a9ef5604059d`).
> **Clean-room notice**: Only architectural specifications, CSS custom property tokens, layout geometry, and interaction conventions are documented here. No proprietary Obsidian source code or assets are copied into `obsidian-next`.

---

## 1. Core Layout Geometry
- **Left Ribbon**: `--ribbon-width: 44px`
- **View / Tab Header**: `--header-height: 40px`
- **Tab Max Width**: `--tab-max-width: 320px`
- **Readable Line Width**: `--file-line-width: 700px`
- **Border Radii**: `--radius-s: 4px`, `--radius-m: 8px`, `--radius-l: 12px`
- **Typography Scale**:
  - `--font-ui-smaller: 12px` (status bar)
  - `--font-ui-small: 13px` (nav items, tabs, inspector)
  - `--font-ui-medium: 15px` (modals, headings)
  - `--font-text-size: 16px` (editor/reading body)
  - Headings: `h1: 1.618em`, `h2: 1.462em`, `h3: 1.318em`, `h4: 1.188em`, `h5: 1.076em`, `h6: 1em`
  - Inline title size: matches `h1` (`1.618em`)

## 2. Color Palette & Theme Tokens
Accent (shared HSL): `--accent-h: 258`, `--accent-s: 88%`, `--accent-l: 66%` (`#7c3aed` / `#8b5cf6` / `#a78bfa` family).

### Dark Theme (Default)
| Token | Value | Role |
| :--- | :--- | :--- |
| `--color-base-00` | `#1C1C1C` | Primary editor / canvas background |
| `--color-base-05` | `#212121` | Subtle elevated surface |
| `--color-base-10` | `#232323` | Alt primary / code block / properties |
| `--color-base-20` | `#282828` | Sidebars & ribbon (`--background-secondary`) |
| `--color-base-25` | `#2e2e2e` | Form fields / active tab hover |
| `--color-base-30` | `#333333` | Borders & dividers (`--background-modifier-border`) |
| `--color-base-35` | `#3f3f3f` | Hover interactive controls |
| `--color-base-40` | `#555555` | Focus rings / muted icons |
| `--color-base-50` | `#666666` | Faint text (`--text-faint`) |
| `--color-base-60` | `#999999` | Secondary labels |
| `--color-base-70` | `#b3b3b3` | Muted text (`--text-muted`) |
| `--color-base-100` | `#dadada` | Normal text (`--text-normal`) |

### Light Theme
| Token | Value | Role |
| :--- | :--- | :--- |
| `--color-base-00` | `#ffffff` | Primary background |
| `--color-base-05` | `#fcfcfc` | Alt secondary |
| `--color-base-10` | `#fafafa` | Alt primary |
| `--color-base-20` | `#f6f6f6` | Sidebars & ribbon |
| `--color-base-25` | `#efefef` | Inputs / subtle hover |
| `--color-base-30` | `#e4e4e4` | Borders & dividers |
| `--color-base-35` | `#dadada` | Hover controls |
| `--color-base-50` | `#ababab` | Faint text |
| `--color-base-60` | `#707070` | Secondary labels |
| `--color-base-70` | `#5c5c5c` | Muted text |
| `--color-base-100` | `#222222` | Normal text |

### Semantic & Callout RGB Tokens
- Red: `233, 49, 71` (`danger`, `error`, `failure`, `bug`)
- Orange: `236, 117, 0` (`warning`, `attention`, `caution`, `question`)
- Yellow: `224, 172, 0` (highlights / pending)
- Green: `8, 185, 78` (`success`, `check`, `done`)
- Cyan: `0, 191, 188` (`abstract`, `summary`, `tldr`, `tip`, `hint`)
- Blue: `8, 109, 221` (`info`, `todo`)
- Purple: `120, 82, 238` (`important`, `example`, accent)
- Pink: `213, 57, 132`

## 3. Supported Callout Types (26 Types)
`abstract`, `summary`, `tldr`, `info`, `todo`, `important`, `tip`, `hint`, `success`, `check`, `done`, `question`, `help`, `faq`, `warning`, `attention`, `caution`, `failure`, `fail`, `missing`, `danger`, `error`, `bug`, `example`, `quote`, `cite`.

## 4. Core Keyboard Shortcuts (Desktop)
| Shortcut | Action |
| :--- | :--- |
| `Ctrl+O` | Quick Switcher (fuzzy note jump) |
| `Ctrl+P` | Command Palette |
| `Ctrl+Shift+F` | Global Search (focus left search panel) |
| `Ctrl+E` | Cycle Editor Mode (Live Preview ↔ Reading View ↔ Source) |
| `Ctrl+N` | Create New Note |
| `Ctrl+W` | Close Active Tab |
| `Ctrl+Tab` / `Ctrl+Shift+Tab` | Next / Previous Tab |
| `Ctrl+\` | Split Active Pane Right |
| `Alt+←` / `Alt+→` | Navigate History Back / Forward |
| `Ctrl+,` | Open Settings |
| `Ctrl+S` | Force Immediate Save + Sync |
| `Ctrl+G` | Open Unified 3D Physics + Time-Axis Graph |

## 5. `.obsidian` Vault Config Compatibility (Implemented in v1)
- `.obsidian/app.json`:
  - `showInlineTitle` (boolean)
  - `readableLineLength` (boolean)
  - `strictLineBreaks` (boolean)
  - `foldHeading` / `foldIndent` (boolean)
  - `alwaysUpdateLinks` (boolean — auto-rewrite wikilinks on rename)
- `.obsidian/appearance.json`: `theme` (`"obsidian"` → dark, `"moonstone"` → light), `enabledCssSnippets`
- `.obsidian/graph.json`: `showTags`, `showOrphans`, `hideUnresolved`, `centerStrength`, `repelStrength`, `linkStrength`, `linkDistance`
- `.obsidian/snippets/hide-subnotes.css`: hides folders matching `*_sub*` from File Explorer

## 6. Explicitly Excluded (User Decisions)
- Canvas, Bases (Excel DB), Daily Notes, Templates, Note Composer, WebViewer, dedicated Bookmarks pane, Academia Suite (deferred post-v1), LLM Chat sidebar.
