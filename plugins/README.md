# Stratum Plugins (`plugins/`)

이 디렉터리는 **Stratum**의 워크플로우 플러그인을 두는 곳입니다.
Core(에디터 · 뷰어 · 3D 그래프 · Hybrid RRF · Drag-Out · 단일 MCP)는 깨끗하게 유지하고,
번들 워크플로우(`exam-analyzer`, `chat-gemini-cli`, `pickle-handoff`, `office-converter`)는
아래 최소 매니페스트 규약에 따라 탈부착합니다.

## 폴더 구조

```text
plugins/
└── <plugin-id>/
    ├── manifest.json     # 필수: 메타데이터, 권한, 확장 포인트 선언
    ├── ui/               # 선택: 패널/명령 프론트엔드
    └── worker/           # 선택: inbox 처리기 또는 로컬 HTTP/stdio 워커
```

## `manifest.json` 최소 스키마

```json
{
  "id": "exam-analyzer",
  "name": "시험지 자동 분석기",
  "version": "0.1.0",
  "description": "inbox/exam/에 투입된 PDF/이미지를 분석해 내신/ 초안을 생성합니다.",
  "permissions": ["vault:read", "vault:write", "inbox:process"],
  "contributes": {
    "inbox": ["exam"],
    "ui": ["inspector-tab"]
  },
  "default_enabled": false
}
```

### 필드 규칙
- `id`: 소문자 영문/숫자/하이픈(`^[a-z0-9][a-z0-9-]{1,48}$`). **반드시 폴더명과 일치**해야 합니다.
- `name`, `version`: 필수 문자열.
- `description`: 선택 문자열.
- `permissions`: 선택 문자열 배열. 허용 값:
  - `vault:read`
  - `vault:write`
  - `inbox:process`
  - `network`
  - `shell:open`
  - `ui:panel`
  - `ui:command`
- `contributes`: 선택 JSON 객체. 허용 키:
  - `inbox`, `ui`, `commands`, `worker`
- `default_enabled`: 선택 불리언 (기본값 `false`).

## 활성화 상태 저장 위치 (고장 격리 · Git 분리)
- 사용자별 플러그인 ON/OFF 상태는 레포를 오염시키지 않도록 앱 데이터 폴더에 별도로 저장됩니다:
  - Windows: `%LOCALAPPDATA%\stratum\plugin-state.json`
  - macOS / Linux: `~/.local/share/stratum/plugin-state.json` (`$XDG_DATA_HOME/stratum/plugin-state.json`)
- 형식 (Rust `serde` 직결 호환 순수 JSON):
  ```json
  {
    "enabled": {
      "exam-analyzer": true
    }
  }
  ```
- 잘못된 `manifest.json`은 서버를 중단시키지 않으며, `SettingsModal`에 오류 상태로 격리 표시됩니다.
