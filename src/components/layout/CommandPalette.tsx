import { useEffect, useMemo, useState } from 'react';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';
import { fuzzyScore } from '../../utils/markdown';

interface Cmd {
  id: string;
  label: string;
  shortcut?: string;
  run: () => void;
}

export function CommandPalette() {
  const { tx } = useI18n();
  const {
    modal,
    setModal,
    activePaneId,
    activeTab,
    activeNotePath,
    openGraph3D,
    openKanban,
    openChronicle,
    createNewNote,
    splitPane,
    setTabViewMode,
    setLeftOpen,
    setLeftMode,
    setRightOpen,
    setRightMode,
    theme,
    setTheme,
    readableLineLength,
    setReadableLineLength,
    forceSaveNote,
    hasUiContribution,
    hasInboxContribution,
    openReviewModal,
    notify,
  } = useWorkspace();

  const [query, setQuery] = useState('');
  const [sel, setSel] = useState(0);

  useEffect(() => {
    if (modal === 'palette') {
      setQuery('');
      setSel(0);
    }
  }, [modal]);

  useEffect(() => {
    if (modal === 'palette') {
      document.querySelector('.modal-body .palette-item.selected')?.scrollIntoView({ block: 'nearest' });
    }
  }, [modal, sel]);

  const commands = useMemo<Cmd[]>(() => {
    const list: Cmd[] = [
      { id: 'graph-open', label: tx('통합 3D 물리+시간축 그래프 열기', 'Open Unified 3D Physics + Time-Axis Graph'), shortcut: 'Ctrl+G', run: () => openGraph3D() },
      { id: 'graph-split', label: tx('우측 분할 창으로 3D 그래프 열기', 'Open 3D Graph in Right Split'), run: () => openGraph3D({ split: 'row' }) },
      ...(hasUiContribution('kanban-tab')
        ? [
            { id: 'kanban-open', label: tx('핸드오프 칸반 보드 열기', 'Open Handoff Kanban Board'), run: () => openKanban() },
            { id: 'kanban-split', label: tx('우측 분할 창으로 핸드오프 칸반 열기', 'Open Handoff Kanban in Right Split'), run: () => openKanban({ split: 'row' }) },
          ]
        : []),
      { id: 'chronicle-open', label: tx('의사결정 연대기 (Chronicle) 열기', 'Open Decision Chronicle'), run: () => openChronicle() },
      { id: 'chronicle-split', label: tx('우측 분할 창으로 의사결정 연대기 열기', 'Open Decision Chronicle in Right Split'), run: () => openChronicle({ split: 'row' }) },
      { id: 'note-new', label: tx('새 노트 만들기', 'Create New Note'), shortcut: 'Ctrl+N', run: () => void createNewNote() },
      { id: 'switcher', label: tx('빠른 전환기 열기', 'Open Quick Switcher'), shortcut: 'Ctrl+O', run: () => setModal('switcher') },
      {
        id: 'search',
        label: tx('검색 열기 (의미/키워드)', 'Open Search'),
        shortcut: 'Ctrl+Shift+F',
        run: () => {
          setLeftOpen(true);
          setLeftMode('search');
        },
      },
      { id: 'split-r', label: tx('현재 탭 우측으로 분할', 'Split Active Pane Right'), shortcut: 'Ctrl+\\', run: () => splitPane(activePaneId, 'row') },
      { id: 'split-d', label: tx('현재 탭 아래로 분할', 'Split Active Pane Down'), run: () => splitPane(activePaneId, 'column') },
      {
        id: 'mode-live',
        label: tx('편집기 모드: Live Preview (실시간)', 'Editor Mode: Live Preview'),
        run: () => activeTab?.kind === 'markdown' && setTabViewMode(activePaneId, activeTab.id, 'live'),
      },
      {
        id: 'mode-reading',
        label: tx('편집기 모드: Reading View (읽기)', 'Editor Mode: Reading View'),
        run: () => activeTab?.kind === 'markdown' && setTabViewMode(activePaneId, activeTab.id, 'reading'),
      },
      {
        id: 'mode-source',
        label: tx('편집기 모드: Source (원문)', 'Editor Mode: Source'),
        run: () => activeTab?.kind === 'markdown' && setTabViewMode(activePaneId, activeTab.id, 'source'),
      },
      { id: 'proposals', label: tx('검수 센터 열기 (AI 수정 제안)', 'Open Review Center (AI Edit Proposals)'), shortcut: 'Ctrl+Shift+R', run: () => openReviewModal('proposals') },
      ...(hasInboxContribution('exam')
        ? [{ id: 'exam-analyzer', label: tx('시험지 검수 열기', 'Open Exam Analyzer'), run: () => openReviewModal('exams') }]
        : []),
      ...(hasInboxContribution('office')
        ? [{ id: 'office-converter', label: tx('문서 변환기 열기 (HWP/HWPX/PPTX/DOCX/XLSX → 마크다운)', 'Open Document Converter (HWP/HWPX/PPTX/DOCX/XLSX → Markdown)'), run: () => openReviewModal('office') }]
        : []),
      { id: 'lint', label: tx('문서 건강 점검 (깨진 링크·고아·속성)', 'Run Vault Health Check (broken links, orphans, properties)'), run: () => setModal('lint') },
      { id: 'recovery', label: tx('현재 노트 File Recovery 스냅샷 복원', 'Restore File Recovery Snapshot for Active Note'), run: () => setModal('recovery') },
      { id: 'git', label: tx('Git 상태 및 스냅샷 커밋', 'Git Status & Snapshot Commit'), run: () => setModal('git') },
      ...(hasUiContribution('inspector-chat')
        ? [
            {
              id: 'chat-panel',
              label: tx('우측 패널: AI 채팅 (RAG + 인라인 인용)', 'Right Panel: AI Chat (RAG + Inline Citations)'),
              run: () => {
                setRightOpen(true);
                setRightMode('chat');
              },
            },
          ]
        : []),
      {
        id: 'ai-panel',
        label: tx('우측 패널: AI 추천 노트 & 위키링크 제안', 'Right Panel: AI Recommended Notes & Wikilinks'),
        run: () => {
          setRightOpen(true);
          setRightMode('ai');
        },
      },
      {
        id: 'local-graph',
        label: tx('우측 패널: 로컬 1~2 Hop 미니 그래프', 'Right Panel: Local 1-2 Hop Mini Graph'),
        run: () => {
          setRightOpen(true);
          setRightMode('local-graph');
        },
      },
      {
        id: 'save-now',
        label: tx('현재 노트 즉시 저장 및 증분 색인', 'Save Active Note & Incremental Index'),
        shortcut: 'Ctrl+S',
        run: () => {
          if (activeNotePath) {
            void forceSaveNote(activeNotePath).then(() => notify(tx('저장 및 동기화 완료', 'Saved and synced')));
          }
        },
      },
      {
        id: 'theme',
        label: tx(`테마 전환 (현재: ${theme === 'dark' ? 'Dark' : 'Light'})`, `Toggle Theme (Current: ${theme === 'dark' ? 'Dark' : 'Light'})`),
        run: () => setTheme(theme === 'dark' ? 'light' : 'dark'),
      },
      {
        id: 'readable',
        label: tx(`읽기 폭 제한 토글 (${readableLineLength ? '켜짐' : '꺼짐'})`, `Toggle Readable Line Length (${readableLineLength ? 'ON' : 'OFF'})`),
        run: () => setReadableLineLength(!readableLineLength),
      },
      { id: 'settings', label: tx('설정 열기', 'Open Settings'), shortcut: 'Ctrl+,', run: () => setModal('settings') },
    ];
    return list;
  }, [activeNotePath, activePaneId, activeTab, createNewNote, forceSaveNote, hasUiContribution, hasInboxContribution, notify, openChronicle, openGraph3D, openKanban, openReviewModal, readableLineLength, setLeftMode, setLeftOpen, setModal, setReadableLineLength, setRightMode, setRightOpen, setTabViewMode, setTheme, splitPane, theme, tx]);

  const ranked = useMemo(() => {
    const q = query.trim();
    if (!q) return commands;
    return commands
      .map((c) => ({ c, s: fuzzyScore(q, c.label) }))
      .filter((x) => x.s > 0)
      .sort((a, b) => b.s - a.s)
      .map((x) => x.c);
  }, [commands, query]);

  if (modal !== 'palette') return null;

  const exec = (idx: number) => {
    const item = ranked[idx];
    if (!item) return;
    setModal(null);
    item.run();
  };

  return (
    <div className="modal-backdrop" onClick={() => setModal(null)}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <input
            autoFocus
            className="ui-input"
            placeholder={tx('명령어 검색...', 'Search commands...')}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setSel(0);
            }}
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown') {
                e.preventDefault();
                setSel((s) => Math.min(Math.max(0, ranked.length - 1), s + 1));
              } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                setSel((s) => Math.max(0, s - 1));
              } else if (e.key === 'Enter') {
                e.preventDefault();
                exec(sel);
              } else if (e.key === 'Escape') {
                setModal(null);
              }
            }}
          />
        </div>
        <div className="modal-body" style={{ padding: 6 }}>
          {ranked.map((cmd, i) => (
            <div
              key={cmd.id}
              className={`palette-item ${i === sel ? 'selected' : ''}`}
              onMouseEnter={() => setSel(i)}
              onClick={() => exec(i)}
            >
              <span>{cmd.label}</span>
              {cmd.shortcut && <span className="palette-shortcut">{cmd.shortcut}</span>}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
