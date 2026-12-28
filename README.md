# Stratum

![Version](https://img.shields.io/badge/version-v0.2.0--beta-e09145)
[![CI](https://github.com/jjunsseo0219/stratum/actions/workflows/ci.yml/badge.svg)](https://github.com/jjunsseo0219/stratum/actions/workflows/ci.yml)
![Platform](https://img.shields.io/badge/platform-Windows%20verified%20%7C%20macOS%2FLinux%20untested-78716c)
![License](https://img.shields.io/badge/license-MIT-4ca87b)

[English](README.en.md) | 한국어

AI 에이전트가 함께 읽고·제안하고·검증하는 로컬 마크다운 위키 워크스페이스 (Electron + React + Starlette + Three.js).

Stratum은 모든 상태(노트, 변경 제안, 핸드오프 카드, 채팅 로그, 자동화 로그)를 **순수 파일(Markdown / YAML / JSON / JSONL)** 로 유지하며, 사람의 수동 개입을 최소화하는 **자동화 워커 · 결정 감사 로그(Decision Audit Trail) · 의사결정 연대기(Chronicle) · 3D 지식 그래프**를 하나로 통합합니다.

![Stratum 통합 3D 시간축 지식 그래프](assets/stratum-3d-graph.jpg)

---

## 주요 기능

- **에디터 & 볼트 워크스페이스**: CodeMirror 6 기반 마크다운 에디터, 실시간 프리뷰(GFM / KaTeX / Mermaid), 위키링크(`[[...]]`), 백링크, 분할 탭, 노트 미리보기 팝오버, 4종 테마 팔레트.
- **통합 3D 지식 그래프 & Hebbian 시냅스**:
  - `d3-force` 물리 연산을 Web Worker로 분리하고, 무광 GLSL 임포스터 노드(연결 수 비례 크기 조절)와 단일 HiDPI 2D 캔버스 라벨 오버레이로 부드럽게 렌더링합니다.
  - **Hebbian 가중치 그래프(`Schema v3`)**: 의미 유사도, 구조 밀도, 동시 열람(co-access)을 결합해 노트 간 연결 강도(시냅스)를 계산합니다.
  - **GPU Bézier 리본 엣지**: 적응형 오토레인지로 약한 배경 연결은 은은하게, 강한 핵심 연결은 선명하게 강조합니다.
- **Zero-Model 내장 시맨틱 검색 (4-Signal RRF)**:
  - 별도 임베딩 모델 다운로드 없이(**추가 모델 0MB**) SQLite `FTS5` + 로컬 `LSA` + 그래프 구조/Hebbian 가중치를 결합해 검색합니다.
  - 400노트 기준 벤치마크: Recall@5 **86.7%**, P50 **8.74ms**, MRR@10 **0.658**.
- **AI 제안 검토 & 결정 감사 로그(Decision Audit Trail)**:
  - AI는 파일을 바로 덮어쓰지 않고 `proposals/*.json`으로 변경안을 제출합니다.
  - 사용자는 UI에서 `AI 원안`을 검토·편집(`수정 후 반영`)하거나 반려하며 판단 메모를 남길 수 있습니다.
  - `AI 원안 ↔ 내 수정본 ↔ 최종 반영` 3-way Diff와 `decided_by` / `decided_at` / `note` 기록이 타임라인과 연대기에 남습니다.
- **무관리 자동화 워커(`AutomationService`)**: `inbox/{exam,office}` 감시(디바운스·오류 격리) 및 결정론적 저위험 변경안 자동 승인 게이트.
- **의사결정 연대기(`Chronicle`)**: 변경 이력, `_LOG.md`, `past/*.md`, Git 커밋, `proposal_audit` 5대 소스를 모아 월별 관심사 변화와 회고 리포트를 생성합니다.
- **번들 플러그인** (`plugins/`):
  - `chat-gemini-cli`: 인용(`[1]`)·`@` 멘션 지원 로컬 AI 채팅 패널 (`rag-fallback` 기본 내장).
- **외부 공식 플러그인 (`stratum-plugins` 모노레포로 분리)**:
  - `exam-analyzer`: PDF 추출·그레이스케일 압축·초안 노트 생성(`확인 필요`).
  - `office-converter`: `.hwpx` / `.hwp` / `.docx` / `.pptx` / `.xlsx` / `.csv` → `.md` 변환.
  - `pickle-handoff`: 순수 마크다운 카드 기반 5컬럼 멀티 에이전트 핸드오프 칸반 보드.
  - 설정 → **플러그인** 탭의 **플러그인 설치 (.zip)** 또는 `STRATUM_USER_PLUGINS_DIR`(`%LOCALAPPDATA%/stratum/plugins`)로 설치·제거할 수 있습니다.

---

## 요구 사항

- **OS**: **Windows에서 검증 완료** (`macOS` / `Linux`는 아직 미검증 — 동작 리포트·PR 환영)
- **Node.js** 20+ (권장 22/24)
- **Python** 3.11+
- (선택) Git — 타임라인·연대기·직접 편집 Diff 추적에 사용됩니다.

---

## 빠른 시작

### 1. AI에게 맡겨서 한 번에 설치·연결하기 (Claude Code / Cursor / Antigravity)

아래 문장을 AI 채팅에 그대로 붙여 넣으면 저장소 클론 → 설치 → MCP 연결까지 한 번에 진행합니다:

```text
https://github.com/jjunsseo0219/stratum 저장소를 이 PC에 설치하고 MCP 서버까지 안전하게 연결해 줘.
1. 현재 폴더(또는 내가 지정하는 경로)에 저장소를 clone 하고, OS에 맞는 설치 스크립트(Windows: setup.bat, macOS/Linux: ./setup.sh)를 실행해.
2. 내 MCP 설정 파일(Claude Desktop / Cursor / Antigravity 등)을 찾고, 수정 전 `.bak`으로 백업한 뒤 기존 설정은 유지하고 `stratum` 항목만 병합해. (`.venv` Python 절대 경로와 `mcp_server/server.py` 절대 경로, `STRATUM_VAULT` 경로 사용)
3. 완료 후 앱 실행 방법과 MCP 재시작 필요 여부를 알려줘.
```

### 2. 원클릭 설치·실행 (초보자 권장)

1. 저장소를 내려받습니다. (`git clone` 또는 GitHub의 **Code → Download ZIP** 후 압축 해제)
2. 아래 요구 프로그램이 설치되어 있는지 확인합니다: **Node.js 20+**, **Python 3.11+** (Windows 설치 시 *Add Python to PATH* 체크)
3. OS에 맞는 스크립트를 실행합니다:
   - **Windows**: `setup.bat` 더블클릭 (최초 1회) → 완료 후 `start.bat` 더블클릭으로 실행
   - **macOS / Linux**:
     ```bash
     chmod +x setup.sh start.sh
     ./setup.sh   # 최초 1회
     ./start.sh   # 실행
     ```

### 3. 수동 설치·개발 모드

```bash
# 1. 프론트엔드 의존성 설치
npm install

# 2. Python 가상환경 생성 및 백엔드 의존성 설치
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
# macOS / Linux
# source .venv/bin/activate
pip install -r requirements.txt

# 3. 환경 변수 설정 (선택 — `.env` 파일은 시작 시 자동 로드되며 기본값으로도 동작합니다)
cp .env.example .env

# 4. 실행 (프로덕션 빌드 후 Electron 실행)
npm start

# 또는 개발 모드 (Vite + Electron 핫 리로드)
npm run dev
```

Electron 없이 백엔드와 웹 프론트를 따로 실행할 수도 있습니다:

> **보안 주의 (로컬 전용):** 보안 패치 이후 백엔드는 기본으로 무작위 `STRATUM_TOKEN`을 생성합니다. Electron 없이 브라우저에서 `dev:web`으로 접속하려면 **신뢰된 로컬 개발 환경에서만** `STRATUM_ALLOW_NO_AUTH=1`을 지정하세요. (Electron 실행 시에는 `.env` 설정과 무관하게 항상 토큰 인증이 강제됩니다.)

```bash
# 터미널 1 (macOS / Linux)
STRATUM_ALLOW_NO_AUTH=1 npm run dev:server
# 터미널 1 (Windows PowerShell)
# $env:STRATUM_ALLOW_NO_AUTH="1"; npm run dev:server

# 터미널 2
npm run dev:web
```

---

## 환경 변수

모든 경로와 보안 옵션은 환경 변수 또는 저장소 루트의 `.env` 파일(자동 로드, 기존 OS 환경 변수 우선)로 재정의할 수 있으며, 미설정 시 안전한 기본값을 사용합니다. 상세 목록은 [.env.example](.env.example)을 참고하세요.

| 변수 | 설명 | 기본값 |
| --- | --- | --- |
| `STRATUM_VAULT` | 마크다운 위키 볼트 경로 | `~/stratum-vault` |
| `STRATUM_PYTHON` | Electron 및 npm 스크립트가 실행할 Python 경로 | `.venv` 자동 탐색 후 `python`/`python3` |
| `STRATUM_APP_DATA_DIR` | 복구·제안·채팅·자동화 상태 저장 경로 | `%LOCALAPPDATA%/stratum` (Windows) / `~/.local/share/stratum` (macOS/Linux) |
| `STRATUM_TOKEN` | HTTP/SSE API용 UI 마스터 인증 토큰 | Electron 자동 생성 / Standalone 무작위 생성 |
| `STRATUM_AGENT_TOKEN` | MCP·에이전트 전용 제한 스코프 토큰(`runtime.json`) | Electron 자동 생성 / Standalone 무작위 생성 |
| `STRATUM_ALLOW_NO_AUTH` | `1` 설정 시 Standalone 로컬 개발 전용 무인증 허용 (Electron은 항상 `0` 강제) | `0` |
| `STRATUM_ALLOWED_ORIGINS` | 추가 허용 CORS Origin 목록(쉼표 구분) | 빈 값 (로컬 기본 Origin만 허용) |
| `STRATUM_INBOX_DIR` | 자동화 워커가 감시할 `inbox` 폴더 | `<APP_DATA_DIR>/inbox` |
| `STRATUM_HANDOFF_DIR` | 핸드오프 칸반 카드 폴더 | `<APP_DATA_DIR>/handoff` |
| `STRATUM_PROPOSALS_BACKUP_DIR` | 변경 제안 감사 백업 미러 경로 | `<APP_DATA_DIR>/audit/proposals` |
| `STRATUM_LOG_DIR` | (선택) 외부 로컬 RAG(`rag_engine.py`) 경로 | `~/.stratum/rag` |
| `STRATUM_USE_RAG` | `1` 설정 시 외부 로컬 RAG DB 연동 활성화 | `0` |
| `STRATUM_AUTOMATION_WORKER` | `0` 설정 시 백그라운드 자동화 워커 비활성화 | `1` |
| `STRATUM_USER_PLUGINS_DIR` | 외부(사용자 설치) 플러그인 경로 | `<APP_DATA_DIR>/plugins` |
| `STRATUM_EXAM_CATEGORY` | `exam-analyzer` 출력 카테고리 폴더 재정의 | 자동 탐지/기본값 |
| `STRATUM_SOFFICE_EXE` | `office-converter` LibreOffice 실행 파일 경로 | 자동 탐지 |
| `STRATUM_DISABLE_DOTENV` | `1` 설정 시 `.env` 자동 로드 비활성화 | `0` |

---

## 아키텍처 요약

```text
stratum/
├── electron/         # Electron 메인/프리로드 프로세스, runtime.json 브리지
├── mcp_server/       # 독립형 stdio MCP 서버(server.py) 및 브리지(stratum_bridge.py)
├── scripts/          # 크로스플랫폼 Python 실행 러너(run-python.mjs)
├── src/              # React 19 + TypeScript + Vite 프론트엔드
│   ├── api/          # client.ts (HTTP/SSE + X-Stratum-Token) / desktop.ts (IPC 경계)
│   ├── components/   # 에디터, 3D 그래프, 칸반, 연대기, 제안 검토 모달 등
│   └── state/        # 워크스페이스 상태 관리
├── server/           # Starlette 백엔드, Zero-Model 검색/Hebbian 그래프, 자동화 워커, 감사 로그, 연대기
│   └── tests/        # unittest 기반 격리 테스트 스위트
├── plugins/          # manifest.json 기반 번들 플러그인
└── docs/             # 계약/설계 문서
```

---

## MCP 서버 연결 (Claude Code / Cursor / Antigravity)

Stratum은 외부 DB 없이 바로 동작하는 **독립형 stdio MCP 서버**([mcp_server/server.py](mcp_server/server.py))를 기본 내장하고 있습니다. **11개 내장 코어 도구**(`search_wiki`, `read_wiki_note`, `open_note`, `propose_edit`, `list_pending_reviews`, `inbox_submit`, `automation_status`, `automation_run_now`, `vault_lint`, `vault_chronicle`, `generate_chronicle_report`)를 제공하며, Stratum 앱이 꺼져 있어도 순수 파일 모드로 정상 동작합니다.

`handoff_*`, `exam_analyze`, `office_convert` 등 플러그인 전용 도구는 해당 외부 플러그인을 설치하고 활성화하면 자동으로 동적 등록됩니다.

MCP 클라이언트 설정에 아래 JSON을 추가하세요:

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

## 테스트

```bash
# 프론트엔드 단위 테스트 (Vitest)
npm test

# 백엔드 단위 테스트 (unittest — .venv / python / python3 자동 탐지)
npm run test:server

# 전체 타입체크 및 빌드 (TypeScript + Vite + Electron)
npm run build
```

`mcp_server/stratum_bridge.py`는 저장소에 기본 내장되어 있으며, `npm run test:server` 실행 시 로컬 `.env` 오염을 막기 위해 `STRATUM_DISABLE_DOTENV=1`이 자동으로 적용됩니다.

---

## 기여하기

버그 제보, 개선 제안, 문서 수정, PR 모두 환영합니다.

- 개발 환경 설정 및 PR 규칙: [CONTRIBUTING.md](CONTRIBUTING.md)
- 행동 강령: [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
- 변경 이력: [CHANGELOG.md](CHANGELOG.md)
- 보안 취약점 제보: [SECURITY.md](SECURITY.md)

---

## 라이선스

[MIT License](LICENSE)
