import { PanelRight, Sparkles, X } from 'lucide-react';
import { Suspense, lazy, useEffect } from 'react';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';
import { FileExplorer } from '../sidebar/FileExplorer';
import { RightInspector } from '../sidebar/RightInspector';
import { SearchPanel } from '../sidebar/SearchPanel';
import { BackendStatusBanner } from './BackendStatusBanner';
import { PagePreviewPopover } from './PagePreviewPopover';
import { PromptDialog } from './PromptDialog';
import { Ribbon } from './Ribbon';
import { SplitWorkspace } from './SplitWorkspace';

const GitCommitModal = lazy(() => import('../sidebar/GitCommitModal').then((m) => ({ default: m.GitCommitModal })));
const LintModal = lazy(() => import('../sidebar/LintModal').then((m) => ({ default: m.LintModal })));
const ProposalReviewModal = lazy(() =>
  import('../sidebar/ProposalReviewModal').then((m) => ({ default: m.ProposalReviewModal }))
);
const RecoveryModal = lazy(() => import('../sidebar/RecoveryModal').then((m) => ({ default: m.RecoveryModal })));
const SettingsModal = lazy(() => import('../sidebar/SettingsModal').then((m) => ({ default: m.SettingsModal })));
const TimelineDiffModal = lazy(() =>
  import('../sidebar/TimelineDiffModal').then((m) => ({ default: m.TimelineDiffModal }))
);
const CommandPalette = lazy(() => import('./CommandPalette').then((m) => ({ default: m.CommandPalette })));
const QuickSwitcher = lazy(() => import('./QuickSwitcher').then((m) => ({ default: m.QuickSwitcher })));

export function AppShell() {
  const { tx } = useI18n();
  const {
    leftOpen,
    leftMode,
    leftWidth,
    setLeftWidth,
    rightOpen,
    setRightOpen,
    rightWidth,
    setRightWidth,
    rootPane,
    activeNotePath,
    activeTab,
    buffers,
    syncStatus,
    gitStatus,
    pendingProposalsCount,
    reviewExamsCount,
    reviewHandoffsCount,
    automationEnabled,
    hasUiContribution,
    hasInboxContribution,
    openKanban,
    toasts,
    dismissToast,
    modal,
    setModal,
    timelineTarget,
    openReviewModal,
  } = useWorkspace();
  const handoffEnabled = hasUiContribution('kanban-tab');
  const visibleExamCount = hasInboxContribution('exam') ? reviewExamsCount : 0;
  const totalPendingReviews = pendingProposalsCount + visibleExamCount;

  useEffect(() => {
    if (rootPane.type === 'split' && typeof window !== 'undefined' && window.innerWidth < 1160 && rightOpen) {
      setRightOpen(false);
    }
  }, [rootPane.type]);

  const startResizeLeft = (e: React.PointerEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = leftWidth;
    const move = (ev: PointerEvent) => setLeftWidth(Math.max(200, Math.min(520, startW + (ev.clientX - startX))));
    const up = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  };

  const startResizeRight = (e: React.PointerEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = rightWidth;
    const move = (ev: PointerEvent) => setRightWidth(Math.max(220, Math.min(520, startW - (ev.clientX - startX))));
    const up = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  };

  const activeBuf = activeNotePath ? buffers[activeNotePath] : undefined;

  return (
    <div className="app-shell">
      <BackendStatusBanner />
      <div className="app-body">
        <Ribbon />

        {leftOpen && (
          <>
            <aside className="sidebar sidebar-left" style={{ width: leftWidth }}>
              {leftMode === 'explorer' ? <FileExplorer /> : <SearchPanel />}
            </aside>
            <div className="resizer" onPointerDown={startResizeLeft} />
          </>
        )}

        <SplitWorkspace />

        {rightOpen && (
          <>
            <div className="resizer" onPointerDown={startResizeRight} />
            <aside className="sidebar sidebar-right" style={{ width: rightWidth }}>
              <RightInspector />
            </aside>
          </>
        )}
      </div>

      {/* Status Bar */}
      <footer className="status-bar">
        <div className="status-group">
          <span className="status-item hide-narrow" style={{ cursor: 'pointer' }} onClick={() => setModal('palette')}>
            {tx('Ctrl+P 명령어', 'Ctrl+P Commands')}
          </span>
          <span className="status-item hide-narrow" style={{ cursor: 'pointer' }} onClick={() => setModal('switcher')}>
            {tx('Ctrl+O 전환기', 'Ctrl+O Quick Switcher')}
          </span>
          {activeTab?.kind === 'markdown' && activeBuf && (
            <>
              <span className="status-item hide-narrow">
                {activeTab.viewMode === 'live' ? 'Live Preview' : activeTab.viewMode === 'reading' ? 'Reading' : 'Source'}
              </span>
              <span className="status-item">{tx('백링크', 'Backlinks')} {activeBuf.detail.backlinks.length}</span>
              <span className="status-item">
                {activeBuf.detail.word_count.toLocaleString()}{tx('단어', ' words')} · {activeBuf.detail.char_count.toLocaleString()}{tx('자', ' chars')}
              </span>
            </>
          )}
        </div>

        <div className="status-group">
          {totalPendingReviews > 0 && (
            <span
              className="status-item alert"
              style={{ cursor: 'pointer' }}
              onClick={() => openReviewModal('proposals')}
              title={tx('검수 센터 열기 (Ctrl+Shift+R)', 'Open Review Center (Ctrl+Shift+R)')}
            >
              {tx(`검수 대기 ${totalPendingReviews}건`, `${totalPendingReviews} pending review`)}
            </span>
          )}
          {handoffEnabled && reviewHandoffsCount > 0 && (
            <span
              className="status-item alert"
              style={{ cursor: 'pointer' }}
              onClick={() => openKanban()}
              title={tx('핸드오프 칸반 보드 열기', 'Open Handoff Kanban Board')}
            >
              {tx(`핸드오프 확인 ${reviewHandoffsCount}건`, `${reviewHandoffsCount} handoff review`)}
            </span>
          )}
          <span
            className="status-item"
            style={{ cursor: 'pointer', color: automationEnabled ? 'rgb(var(--color-green-rgb))' : 'var(--text-faint)' }}
            onClick={() => setModal('settings')}
            title={tx('자동화 설정 열기', 'Open Automation Settings')}
          >
            {automationEnabled ? tx('자동화 ON', 'Auto ON') : tx('자동화 OFF', 'Auto OFF')}
          </span>
          <span
            className="status-item"
            style={{ cursor: 'pointer' }}
            onClick={() => setModal('settings')}
            title={syncStatus?.mode === 'real' ? tx('로컬 AI 의미 검색이 활성화됨', 'Local AI semantic search ready') : tx('기본 텍스트 검색 모드 (로컬 AI 검색 미연결)', 'Basic text search (local AI search not connected)')}
          >
            <Sparkles size={11} style={{ color: 'var(--color-lavender)' }} />
            {syncStatus?.syncing
              ? tx('색인 중…', 'Indexing…')
              : syncStatus?.mode === 'real'
                ? tx('AI 의미 검색', 'AI Semantic')
                : tx('기본 검색', 'Basic Search')}
          </span>
          {gitStatus?.is_repo && (
            <span className="status-item" style={{ cursor: 'pointer' }} onClick={() => setModal('git')}>
              {tx('Git 변경', 'Git changes')} {gitStatus.change_count ?? 0}
            </span>
          )}
          {!rightOpen && (
            <button className="status-item" title={tx('우측 인스펙터 열기', 'Open Right Inspector')} onClick={() => setRightOpen(true)}>
              <PanelRight size={13} />
            </button>
          )}
        </div>
      </footer>

      {/* Modals & Overlays (mounted lazily only when active) */}
      {modal === 'switcher' && (
        <Suspense fallback={null}>
          <QuickSwitcher />
        </Suspense>
      )}
      {modal === 'palette' && (
        <Suspense fallback={null}>
          <CommandPalette />
        </Suspense>
      )}
      {modal === 'lint' && (
        <Suspense fallback={null}>
          <LintModal />
        </Suspense>
      )}
      {modal === 'proposals' && (
        <Suspense fallback={null}>
          <ProposalReviewModal />
        </Suspense>
      )}
      {modal === 'recovery' && (
        <Suspense fallback={null}>
          <RecoveryModal />
        </Suspense>
      )}
      {modal === 'git' && (
        <Suspense fallback={null}>
          <GitCommitModal />
        </Suspense>
      )}
      {modal === 'settings' && (
        <Suspense fallback={null}>
          <SettingsModal />
        </Suspense>
      )}
      {timelineTarget && (
        <Suspense fallback={null}>
          <TimelineDiffModal />
        </Suspense>
      )}
      <PagePreviewPopover />
      <PromptDialog />

      <div className="toast-container">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.kind === 'error' ? 'error' : ''}`}>
            <span style={{ flex: 1, minWidth: 0 }}>{t.text}</span>
            <button
              type="button"
              className="toast-close"
              onClick={() => dismissToast(t.id)}
              aria-label={tx('알림 닫기', 'Dismiss')}
            >
              <X size={12} />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}
