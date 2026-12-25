import { useEffect, useMemo, useRef, useState } from 'react';
import { Archive, ArrowLeft, ArrowRight, History, Save } from 'lucide-react';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';
import type { EditorViewMode } from '../../types/vault';
import { parseFrontmatter, serializeFrontmatter } from '../../utils/markdown';
import { CodeMirrorLiveEditor } from './CodeMirrorLiveEditor';
import { MarkdownReadingView } from './MarkdownReadingView';
import { PropertiesEditor } from './PropertiesEditor';

interface MarkdownPaneProps {
  paneId: string;
  tabId: string;
  path: string;
  viewMode: EditorViewMode;
}

export function MarkdownPane({ paneId, tabId, path, viewMode }: MarkdownPaneProps) {
  const { tx } = useI18n();
  const {
    config,
    files,
    buffers,
    loadNote,
    updateNoteDraft,
    forceSaveNote,
    setTabViewMode,
    readableLineLength,
    renameVaultEntry,
    archiveVaultNote,
    openWikilink,
    navigateHistory,
    setHoverPreview,
    scheduleCloseHoverPreview,
    requestInput,
    setModal,
    jumpRequest,
    editorInsertRequest,
    notify,
  } = useWorkspace();

  const buf = buffers[path];
  const [titleDraft, setTitleDraft] = useState('');
  const hoverTimer = useRef<number | null>(null);

  useEffect(() => {
    if (!buf) {
      void loadNote(path);
    }
  }, [path, buf, loadNote]);

  useEffect(() => {
    if (buf?.detail.stem) {
      setTitleDraft(buf.detail.stem);
    }
  }, [buf?.detail.stem]);

  const parsed = useMemo(() => parseFrontmatter(buf?.draft ?? ''), [buf?.draft]);

  if (!buf) {
    return <div className="empty-state">{tx('노트를 불러오는 중...', 'Loading note...')}</div>;
  }

  const commitTitleRename = async () => {
    const trimmed = titleDraft.trim();
    if (!trimmed || trimmed === buf.detail.stem) {
      setTitleDraft(buf.detail.stem);
      return;
    }
    const dir = path.includes('/') ? path.slice(0, path.lastIndexOf('/') + 1) : '';
    try {
      await renameVaultEntry(path, `${dir}${trimmed}.md`);
    } catch (err) {
      notify(`이름 변경 실패: ${String(err)}`, 'error');
      setTitleDraft(buf.detail.stem);
    }
  };

  const handlePropertiesChange = (nextFm: Record<string, unknown>) => {
    const rebuilt = serializeFrontmatter(nextFm, parsed.body);
    updateNoteDraft(path, rebuilt);
  };

  const handleBodyChange = (nextBody: string) => {
    const rebuilt = parsed.hasFrontmatter ? serializeFrontmatter(parsed.data, nextBody) : nextBody;
    updateNoteDraft(path, rebuilt);
  };

  const handleArchive = async () => {
    const reason = await requestInput({
      title: tx('past/ 스냅샷 아카이브', 'Archive Snapshot to past/'),
      message: tx('보관 사유를 입력하세요 (선택)', 'Enter an archive reason (optional)'),
      defaultValue: tx('개정판 백업', 'Revision backup'),
      confirmLabel: tx('보관', 'Archive'),
    });
    if (reason === null) return;
    try {
      await archiveVaultNote(path, reason, 'snapshot');
    } catch (err) {
      notify(`${tx('아카이빙 실패', 'Archive failed')}: ${String(err)}`, 'error');
    }
  };

  const onHover = (target: string | null, x: number, y: number) => {
    if (hoverTimer.current) window.clearTimeout(hoverTimer.current);
    if (!target) {
      scheduleCloseHoverPreview(180);
      return;
    }
    hoverTimer.current = window.setTimeout(() => {
      setHoverPreview({ target, x, y });
    }, 300);
  };

  const matchedJump = jumpRequest && jumpRequest.path === path ? jumpRequest : null;
  const matchedInsert = editorInsertRequest && editorInsertRequest.path === path ? editorInsertRequest : null;

  return (
    <div className="md-pane">
      <div className="md-view-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flex: 1 }}>
          <button
            className="icon-btn"
            title={tx('뒤로 가기 (Alt+←)', 'Back (Alt+←)')}
            onClick={() => navigateHistory(-1)}
          >
            <ArrowLeft size={13} />
          </button>
          <button
            className="icon-btn"
            title={tx('앞으로 가기 (Alt+→)', 'Forward (Alt+→)')}
            onClick={() => navigateHistory(1)}
          >
            <ArrowRight size={13} />
          </button>
          <div className="md-breadcrumb" title={path}>
            <span>{buf.detail.category}</span>
            <span>/</span>
            <span style={{ color: 'var(--text-normal)' }}>{buf.detail.stem}</span>
            {buf.saving && <span className="chip accent">{tx('저장 중…', 'Saving…')}</span>}
            {!buf.saving && buf.dirty && <span className="chip warn">{tx('미저장', 'Unsaved')}</span>}
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
          <div className="md-mode-seg" role="tablist" aria-label={tx('편집기 모드', 'Editor mode')}>
            {(['live', 'reading', 'source'] as EditorViewMode[]).map((m) => (
              <button
                key={m}
                className={`md-mode-btn ${viewMode === m ? 'active' : ''}`}
                onClick={() => setTabViewMode(paneId, tabId, m)}
              >
                {m === 'live' ? 'Live' : m === 'reading' ? 'Reading' : 'Source'}
              </button>
            ))}
          </div>

          <button
            className="icon-btn"
            title={tx('즉시 저장 (Ctrl+S)', 'Save now (Ctrl+S)')}
            onClick={() => void forceSaveNote(path).then(() => notify(tx('저장 완료', 'Saved')))}
          >
            <Save size={14} />
          </button>
          <button
            className="icon-btn"
            title={tx('이전 스냅샷 복원', 'Restore Snapshot')}
            onClick={() => setModal('recovery')}
          >
            <History size={14} />
          </button>
          <button
            className="icon-btn"
            title={tx('past/ 개정판 스냅샷 아카이빙', 'Archive snapshot to past/')}
            onClick={() => void handleArchive()}
          >
            <Archive size={14} />
          </button>
        </div>
      </div>

      <div className="md-scroll">
        <div className={`md-inner ${readableLineLength ? 'readable' : ''}`}>
          {(config?.showInlineTitle ?? true) && (
            <input
              className="inline-title-input"
              value={titleDraft}
              onChange={(e) => setTitleDraft(e.target.value)}
              onBlur={() => void commitTitleRename()}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  void commitTitleRename();
                }
              }}
              aria-label="문서 제목"
            />
          )}

          {viewMode !== 'source' && (
            <PropertiesEditor
              frontmatter={parsed.data}
              schemaIssues={buf.detail.schema_issues}
              onChange={handlePropertiesChange}
            />
          )}

          {viewMode === 'reading' ? (
            <MarkdownReadingView body={parsed.body} />
          ) : viewMode === 'live' ? (
            <CodeMirrorLiveEditor
              value={parsed.body}
              mode="live"
              files={files}
              onChange={handleBodyChange}
              onWikilinkClick={(t, sp) => void openWikilink(t, sp ? { split: 'row' } : undefined)}
              onWikilinkHover={onHover}
              jumpLine={matchedJump}
              insertRequest={matchedInsert}
            />
          ) : (
            <CodeMirrorLiveEditor
              value={buf.draft}
              mode="source"
              files={files}
              onChange={(full) => updateNoteDraft(path, full)}
              onWikilinkClick={(t, sp) => void openWikilink(t, sp ? { split: 'row' } : undefined)}
              onWikilinkHover={onHover}
              jumpLine={matchedJump}
              insertRequest={matchedInsert}
            />
          )}
        </div>
      </div>
    </div>
  );
}
