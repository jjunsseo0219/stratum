import {
  FolderClosed,
  FileDiff,
  GitBranch,
  History,
  Kanban,
  Moon,
  Network,
  Plus,
  Search,
  Settings,
  ShieldAlert,
  Sun,
} from 'lucide-react';
import { useI18n } from '../../i18n';
import { useWorkspaceCore } from '../../state/workspaceStore';

export function Ribbon() {
  const { tx } = useI18n();
  const {
    leftOpen,
    setLeftOpen,
    leftMode,
    setLeftMode,
    openGraph3D,
    openKanban,
    openChronicle,
    createNewNote,
    theme,
    setTheme,
    setModal,
    openReviewModal,
    gitStatus,
    pendingProposalsCount,
    reviewExamsCount,
    reviewHandoffsCount,
    hasUiContribution,
    hasInboxContribution,
  } = useWorkspaceCore();
  const handoffEnabled = hasUiContribution('kanban-tab');
  const examEnabled = hasInboxContribution('exam');
  const visibleExamCount = examEnabled ? reviewExamsCount : 0;
  const totalPendingReviews = pendingProposalsCount + visibleExamCount;

  const toggleLeft = (mode: 'explorer' | 'search') => {
    if (leftOpen && leftMode === mode) {
      setLeftOpen(false);
    } else {
      setLeftOpen(true);
      setLeftMode(mode);
    }
  };

  return (
    <aside className="ribbon" aria-label={tx('리본', 'Ribbon')}>
      <div className="ribbon-group">
        <button
          className={`ribbon-btn ${leftOpen && leftMode === 'explorer' ? 'active' : ''}`}
          title={tx('파일 탐색기', 'File Explorer')}
          onClick={() => toggleLeft('explorer')}
        >
          <FolderClosed size={18} />
        </button>
        <button
          className={`ribbon-btn ${leftOpen && leftMode === 'search' ? 'active' : ''}`}
          title={tx('검색 (Ctrl+Shift+F)', 'Search (Ctrl+Shift+F)')}
          onClick={() => toggleLeft('search')}
        >
          <Search size={18} />
        </button>
        <button
          className="ribbon-btn"
          title={tx('새 노트 (Ctrl+N)', 'New Note (Ctrl+N)')}
          onClick={() => void createNewNote()}
        >
          <Plus size={18} />
        </button>
        <button
          className="ribbon-btn"
          title={tx('통합 3D 물리+시간축 그래프 (Ctrl+G)', 'Unified 3D Physics + Time-Axis Graph (Ctrl+G)')}
          onClick={() => openGraph3D()}
        >
          <Network size={18} />
        </button>
        <button
          className="ribbon-btn"
          title={tx('의사결정 연대기 (Chronicle) · 분기/연간 회고', 'Decision Chronicle · Retrospectives')}
          onClick={() => openChronicle()}
        >
          <History size={17} />
        </button>
        {handoffEnabled && (
          <button
            className={`ribbon-btn ${reviewHandoffsCount > 0 ? 'has-alert' : ''}`}
            title={tx(
              `핸드오프 칸반 보드 (확인 필요 ${reviewHandoffsCount}건)`,
              `Handoff Kanban Board (${reviewHandoffsCount} needs review)`
            )}
            onClick={() => openKanban()}
          >
            <Kanban size={17} />
            {reviewHandoffsCount > 0 && (
              <span className="ribbon-badge alert">{Math.min(99, reviewHandoffsCount)}</span>
            )}
          </button>
        )}
        <button
          className={`ribbon-btn ${totalPendingReviews > 0 ? 'has-alert' : ''}`}
          title={tx(
            `검수 센터 (Diff 제안 ${pendingProposalsCount}건${examEnabled ? ` · 시험지 검수 ${visibleExamCount}건` : ''}, Ctrl+Shift+R)`,
            `Review Center (${pendingProposalsCount} diff proposals${examEnabled ? ` · ${visibleExamCount} exam reviews` : ''}, Ctrl+Shift+R)`
          )}
          onClick={() => openReviewModal('proposals')}
        >
          <FileDiff size={17} />
          {totalPendingReviews > 0 && (
            <span className="ribbon-badge alert">{Math.min(99, totalPendingReviews)}</span>
          )}
        </button>
        <button
          className="ribbon-btn"
          title={tx('문서 건강 점검 (깨진 링크·고아 노트·속성 누락)', 'Vault Health Check (broken links, orphans, properties)')}
          onClick={() => setModal('lint')}
        >
          <ShieldAlert size={18} />
        </button>
      </div>

      <div className="ribbon-group">
        <button
          className="ribbon-btn"
          title={tx(
            `Git 스냅샷 커밋 (${gitStatus?.change_count ?? 0}건 변경)`,
            `Git Snapshot Commit (${gitStatus?.change_count ?? 0} changes)`
          )}
          onClick={() => setModal('git')}
        >
          <GitBranch size={17} />
          {(gitStatus?.change_count ?? 0) > 0 && (
            <span className="ribbon-badge">{Math.min(99, gitStatus?.change_count ?? 0)}</span>
          )}
        </button>
        <button
          className="ribbon-btn"
          title={theme === 'dark' ? tx('라이트 테마로 전환', 'Switch to light theme') : tx('다크 테마로 전환', 'Switch to dark theme')}
          onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
        >
          {theme === 'dark' ? <Sun size={17} /> : <Moon size={17} />}
        </button>
        <button
          className="ribbon-btn"
          title={tx('설정 (Ctrl+,)', 'Settings (Ctrl+,)')}
          onClick={() => setModal('settings')}
        >
          <Settings size={17} />
        </button>
      </div>
    </aside>
  );
}
