# Stratum Phase 0 아키텍처 경계선 및 계약 명세

> 내부 식별자·UI·IPC·앱데이터 경로를 **Stratum**으로 통일했습니다.

Phase 0는 이후 Phase 1(`chat-gemini-cli` · `exam-analyzer` · 통합 MCP) 및 Phase 4(`Tauri 2` + `Rust axum` 전환)를
안전하게 얹기 위한 **5가지 단일 경계선**을 코드와 자동화 테스트로 고정합니다.

---

## 1. 프론트엔드 경계선: `src/api/client.ts` vs `src/api/desktop.ts`
- **HTTP / SSE 단일 창구**: `src/api/client.ts`
  - 모든 볼트/검색/그래프/플러그인/제안 API 호출과 인증 헤더(`X-Stratum-Token`)를 담당합니다.
  - React 컴포넌트는 `fetch`를 직접 조합하지 않습니다.
- **데스크톱 전용 최소 브리지**: `src/api/desktop.ts`
  - 렌더러에서 `window.stratum`에 접근하는 **유일한 파일**입니다.
  - 노출 기능: `getBackendConfig`, `openExternal`, `showInFolder(relPath)`, `openWithDefaultApp(relPath)`, `startFileDrag(relPath)`.
  - Electron 메인 프로세스(`electron/main.ts`)는 렌더러로부터 **볼트 상대경로(`relPath`)만** 받아 `VAULT_ROOT` 탈출(`..`)과 민감 파일명을 차단한 뒤 실행합니다.
  - `FileExplorer`의 Drag-Out은 `onDragStart`에서 `e.preventDefault()` 직후 동기 IPC(`ipcRenderer.send('stratum:start-file-drag', relPath)`)로 호출하며, Windows 빈 아이콘 실패 방지를 위해 내장 PNG 폴백 아이콘을 사용합니다.

---

## 2. 통합 MCP 디스커버리 브리지: `%LOCALAPPDATA%\stratum\runtime.json`
실행 중인 Stratum의 동적 포트와 인증 토큰을 통합 MCP 서버(`local-wiki` 확장)가 안전하게 찾을 수 있도록
Electron 메인 프로세스가 백엔드 준비 직후 아래 파일을 원자적으로 생성하고 종료 시 삭제합니다.

```json
{
  "app": "stratum",
  "pid": 12345,
  "backend_pid": 23456,
  "base_url": "http://127.0.0.1:18765",
  "token": "<agent-hex-token>",
  "token_scope": "agent",
  "vault_root": "C:\\Users\\you\\stratum-vault",
  "started_at": "2026-12-23T16:55:00.000Z"
}
```

- **보안 경계**: `runtime.json`에는 제한된 권한의 `STRATUM_AGENT_TOKEN`(`token_scope: "agent"`)만 기록되며, UI 마스터 토큰(`STRATUM_TOKEN`)은 절대 파일에 쓰지 않습니다. 파일 생성 시 소유자 전용 권한(POSIX `0600`)을 적용합니다.

- **Graceful Fallback**: `runtime.json`이 없거나 연결이 거부되면 통합 MCP는 기존 기억 도구(`search_wiki`, `read_wiki_note`, `upsert_wiki_note`)를 그대로 수행합니다.
- **화면 열기 요청**: `POST /api/ui/open-note` (`{ "path": "...", "line": 42, "split": "row" }`) → SSE 이벤트 `open_note_requested` 브로드캐스트.

---

## 3. 경량 플러그인 계약: `plugins/<id>/manifest.json`
- 로더: `server/plugin_loader.py` (`GET /api/plugins`, `POST /api/plugins/{id}/toggle`)
- 상태 파일: `%LOCALAPPDATA%\stratum\plugin-state.json` (`{ "enabled": { "<id>": true } }`)
- 상세 스키마는 [`plugins/README.md`](../plugins/README.md) 참조.
- 파싱/검증 오류는 서버 전체를 죽이지 않고 `valid: false, error: "..."`로 격리됩니다.

---

## 4. `propose_edit` 계약: `/api/proposals` + SSE
- 저장소: `server/proposals.py` → `%LOCALAPPDATA%\stratum\proposals\<proposal_id>.json`
- 상태: `"pending" | "accepted" | "rejected"`
- 주요 엔드포인트:
  - `GET /api/proposals?status=pending|accepted|rejected|all`
  - `GET /api/proposals/{proposal_id}` (전체 `base_content`, `proposed_content`, `diff_lines` 포함)
  - `POST /api/proposals` (`{ "path", "content", "reason", "source" }`) → `proposal_created` SSE 발송
  - `POST /api/proposals/{proposal_id}/accept` (`{ "force"?: bool }`)
    - 생성 시점의 `base_sha256`과 현재 파일 해시가 다르고 `force=false`면 **HTTP 409 Conflict** 반환.
    - 수락 시 기존 파일을 Recovery 스냅샷으로 먼저 백업한 뒤 원자적 저장, 그래프 캐시 무효화, RAG 증분 동기화 예약, `proposal_updated` + `vault_changed` SSE 발송.
  - `POST /api/proposals/{proposal_id}/reject` (`{ "note"?: str }`) → `proposal_updated` SSE 발송.
- `GET /api/health` 응답에 `app: "stratum"`, `pending_proposals` 카운트가 포함됩니다.

---

## 5. `ChatBackend` 프로토콜 및 JSONL 채팅 로그 (`server/chat_backend.py`)
Phase 1 `chat-gemini-cli` 및 향후 SDK/Ollama 어댑터가 구현할 순수 Python 계약:
- Dataclasses: `ChatCitation`, `ChatContextScope`, `ChatMessage`, `ChatStreamEvent`
- Protocol: `ChatBackend` (`backend_id`, `display_name`, `stream_chat`, `abort`, `health`)
- RAG 격리 어댑터: `RagContextAdapter.retrieve_context(query, scope)` (폴더/태그/명시 경로 필터링)
- 로그 헬퍼: `append_jsonl_event`, `read_jsonl_events` (UTF-8 JSONL, Rust `serde` 직결 호환)
