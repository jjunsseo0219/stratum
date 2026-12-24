import { PanelRight, Sparkles } from 'lucide-react';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';
import { FileExplorer } from '../sidebar/FileExplorer';
import { GitCommitModal } from '../sidebar/GitCommitModal';
import { LintModal } from '../sidebar/LintModal';
import { ProposalReviewModal } from '../sidebar/ProposalReviewModal';
import { RecoveryModal } from '../sidebar/RecoveryModal';
import { RightInspector } from '../sidebar/RightInspector';
import { SearchPanel } from '../sidebar/SearchPanel';
import { SettingsModal } from '../sidebar/SettingsModal';
import { TimelineDiffModal } from '../sidebar/TimelineDiffModal';
import { CommandPalette } from './CommandPalette';
import { PagePreviewPopover } from './PagePreviewPopover';
import { QuickSwitcher } from './QuickSwitcher';
import { Ribbon } from './Ribbon';
import { SplitWorkspace } from './SplitWorkspace';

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
    activeNotePath,
    activeTab,
    buffers,
    syncStatus,
    gitStatus,
    pendingProposalsCount,
    reviewExamsCount,
    reviewHandoffsCount,
    automationEnabled,
    isPluginEnabled,
    openKanban,
    toasts,
    setModal,
  } = useWorkspace();
  const handoffEnabled = isPluginEnabled('pickle-handoff');
  const visibleExamCount = isPluginEnabled('exam-analyzer') ? reviewExamsCount : 0;
  const totalPendingReviews = pendingProposalsCount + visibleExamCount;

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
          <span className="status-item" style={{ cursor: 'pointer' }} onClick={() => setModal('palette')}>
            {tx('Ctrl+P 명령어', 'Ctrl+P Commands')}
          </span>
          <span className="status-item" style={{ cursor: 'pointer' }} onClick={() => setModal('switcher')}>
            {tx('Ctrl+O 전환기', 'Ctrl+O Quick Switcher')}
          </span>
          {activeTab?.kind === 'markdown' && activeBuf && (
            <>
              <span className="status-item">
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
              onClick={() => setModal('proposals')}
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
            title={tx('무관리 자동화 설정 열기', 'Open Automation Settings')}
          >
            {automationEnabled ? tx('자동화 ON', 'Auto ON') : tx('자동화 OFF', 'Auto OFF')}
          </span>
          <span className="status-item">
            <Sparkles size={11} style={{ color: 'var(--color-lavender)' }} />
            {syncStatus?.syncing
              ? tx('증분 색인 중…', 'Indexing…')
              : syncStatus?.mode === 'real'
                ? tx('EmbeddingGemma 2 준비', 'EmbeddingGemma 2 Ready')
                : tx('키워드 모드', 'Keyword Mode')}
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

      {/* Modals & Overlays */}
      <QuickSwitcher />
      <CommandPalette />
      <LintModal />
      <ProposalReviewModal />
      <RecoveryModal />
      <GitCommitModal />
      <SettingsModal />
      <TimelineDiffModal />
      <PagePreviewPopover />

      <div className="toast-container">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.kind === 'error' ? 'error' : ''}`}>
            {t.text}
          </div>
        ))}
      </div>
    </div>
  );
}
