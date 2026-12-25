import { useEffect, useState } from 'react';
import { History, RotateCcw, X } from 'lucide-react';
import { api } from '../../api/client';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';
import type { TimelineDiffLine, TimelineDiffResponse, TimelineEvent } from '../../types/vault';

type DiffViewMode = 'diff' | 'full' | 'ai-diff' | 'user-diff' | 'net-diff';

function renderDiffRows(lines: TimelineDiffLine[], emptyText: string) {
  if (!lines || lines.length === 0) {
    return (
      <div style={{ padding: 28, color: 'var(--text-faint)', textAlign: 'center' }}>
        {emptyText}
      </div>
    );
  }
  return (
    <div className="diff-table">
      {lines.map((ln, idx) => (
        <div key={idx} className={`diff-row ${ln.type}`}>
          <span className="diff-ln">{ln.old_line ?? ''}</span>
          <span className="diff-ln">{ln.new_line ?? ''}</span>
          <span className="diff-sign">
            {ln.type === 'add' ? '+' : ln.type === 'del' ? '-' : ln.type === 'hunk' ? '@' : ' '}
          </span>
          <span className="diff-code">{ln.text}</span>
        </div>
      ))}
    </div>
  );
}

export function TimelineDiffModal() {
  const { tx } = useI18n();
  const { timelineTarget, setTimelineTarget, updateNoteDraft, forceSaveNote, requestConfirm, notify } = useWorkspace();
  const [events, setEvents] = useState<TimelineEvent[]>([]);
  const [selected, setSelected] = useState<TimelineEvent | null>(null);
  const [diff, setDiff] = useState<TimelineDiffResponse | null>(null);
  const [view, setView] = useState<DiffViewMode>('diff');
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!timelineTarget) return;
    setSelected(timelineTarget.event || null);
    api
      .noteTimeline(timelineTarget.path)
      .then((res) => {
        setEvents(res.events);
        if (!timelineTarget.event && res.events[0]) {
          setSelected(res.events[0]);
        }
      })
      .catch(() => setEvents([]));
  }, [timelineTarget]);

  useEffect(() => {
    if (!timelineTarget || !selected) {
      setDiff(null);
      return;
    }
    setLoading(true);
    api
      .noteTimelineDiff(timelineTarget.path, selected.source, selected.ref)
      .then((res) => {
        setDiff(res);
        if (res.proposal_audit) {
          setView(res.proposal_audit.user_modified ? 'user-diff' : 'ai-diff');
        } else {
          setView('diff');
        }
      })
      .catch((err) => {
        setDiff(null);
        notify(`Diff 로드 실패: ${String(err)}`, 'error');
      })
      .finally(() => setLoading(false));
  }, [timelineTarget, selected, notify]);

  if (!timelineTarget) return null;

  const restore = async () => {
    if (!diff || !selected) return;
    const ok = await requestConfirm({
      title: tx('시점 복원', 'Restore Version'),
      message: tx(
        `현재 노트를 [${selected.date} · ${selected.label}] 시점의 본문으로 복원할까요?\n(현재 본문은 복구 스냅샷에 자동 백업됩니다.)`,
        `Restore active note to [${selected.date} · ${selected.label}]?\n(Current content is automatically backed up.)`
      ),
      confirmLabel: tx('복원', 'Restore'),
    });
    if (!ok) return;
    updateNoteDraft(timelineTarget.path, diff.snapshot_content);
    await forceSaveNote(timelineTarget.path);
    notify(`${tx('시점 복원 완료', 'Restored version')}: ${selected.date}`);
    setTimelineTarget(null);
  };

  const sourceLabel = (ev: TimelineEvent) => {
    if (ev.source === 'git') return 'Git';
    if (ev.source === 'past') return 'past/';
    if (ev.source === 'proposal') {
      if (ev.proposal_status === 'rejected') return tx('AI 거절', 'AI Rejected');
      if (ev.user_modified) return tx('AI 수정', 'User Edited');
      if (ev.decided_by === 'auto') return tx('AI 자동', 'Auto Approved');
      return tx('AI 수락', 'AI Accepted');
    }
    return '자동저장';
  };

  const sourceClass = (ev: TimelineEvent) => {
    if (ev.source === 'git') return 'accent';
    if (ev.source === 'past') return 'warn';
    if (ev.source === 'proposal') {
      if (ev.proposal_status === 'rejected') return 'warn';
      if (ev.user_modified) return 'accent';
      return 'ok';
    }
    return 'ok';
  };

  const audit = diff?.proposal_audit;

  const activeStats = (() => {
    if (!diff) return null;
    if (audit && view === 'user-diff') return audit.user_edit_stats;
    if (audit && view === 'ai-diff') return audit.ai_stats;
    if (audit && view === 'net-diff') return audit.net_stats;
    return diff.stats;
  })();

  return (
    <div className="modal-backdrop center" onClick={() => setTimelineTarget(null)}>
      <div className="modal-card" style={{ width: 'min(1080px, calc(100vw - 32px))', maxHeight: '85vh' }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flexWrap: 'wrap' }}>
            <History size={16} />
            <strong style={{ fontSize: 14.5 }}>문서 연대기 · 변경점(Diff) 비교</strong>
            <span className="chip" style={{ maxWidth: 280, overflow: 'hidden', textOverflow: 'ellipsis' }}>
              {timelineTarget.path.split('/').pop()}
            </span>
            {activeStats && (
              <>
                <span className="chip ok">+{activeStats.added}</span>
                <span className="chip warn">-{activeStats.removed}</span>
              </>
            )}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            <div className="md-mode-seg">
              {audit ? (
                <>
                  {audit.user_modified && (
                    <button className={`md-mode-btn ${view === 'user-diff' ? 'active' : ''}`} onClick={() => setView('user-diff')}>
                      {tx('내 수정 (AI→최종)', 'My Edits (AI→Final)')}
                    </button>
                  )}
                  <button className={`md-mode-btn ${view === 'ai-diff' ? 'active' : ''}`} onClick={() => setView('ai-diff')}>
                    {tx('AI 제안 (기존→AI)', 'AI Proposal (Base→AI)')}
                  </button>
                  {audit.status === 'accepted' && (
                    <button className={`md-mode-btn ${view === 'net-diff' ? 'active' : ''}`} onClick={() => setView('net-diff')}>
                      {tx('최종 반영 (기존→최종)', 'Net Applied (Base→Final)')}
                    </button>
                  )}
                  <button className={`md-mode-btn ${view === 'diff' ? 'active' : ''}`} onClick={() => setView('diff')}>
                    {tx('현재와 비교', 'Compare Current')}
                  </button>
                  <button className={`md-mode-btn ${view === 'full' ? 'active' : ''}`} onClick={() => setView('full')}>
                    {tx('당시 원문', 'Snapshot Source')}
                  </button>
                </>
              ) : (
                <>
                  <button className={`md-mode-btn ${view === 'diff' ? 'active' : ''}`} onClick={() => setView('diff')}>
                    {tx('변경점 (Diff)', 'Diff')}
                  </button>
                  <button className={`md-mode-btn ${view === 'full' ? 'active' : ''}`} onClick={() => setView('full')}>
                    {tx('당시 원문', 'Snapshot Source')}
                  </button>
                </>
              )}
            </div>
            <button className="icon-btn" onClick={() => setTimelineTarget(null)}>
              <X size={16} />
            </button>
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '280px 1fr', flex: 1, minHeight: 420, overflow: 'hidden' }}>
          <div style={{ borderRight: '1px solid var(--border-subtle)', overflowY: 'auto', padding: '10px 8px' }}>
            {events.length === 0 && (
              <div style={{ fontSize: 12.5, color: 'var(--text-faint)', padding: 12 }}>
                기록된 연대기 이력이 없습니다.
              </div>
            )}
            <div className="tl-list">
              {events.map((ev) => (
                <div
                  key={ev.id}
                  className={`tl-item ${selected?.id === ev.id ? 'active' : ''}`}
                  onClick={() => setSelected(ev)}
                >
                  <span className={`tl-dot ${ev.source}`} />
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 5, marginBottom: 2, flexWrap: 'wrap' }}>
                      <span className={`chip ${sourceClass(ev)}`} style={{ fontSize: 10, padding: '0 6px' }}>
                        {sourceLabel(ev)}
                      </span>
                      <span style={{ fontSize: 11, color: 'var(--text-faint)' }}>{ev.date}</span>
                    </div>
                    <div style={{ fontSize: 12, color: 'var(--text-normal)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {ev.label}
                    </div>
                    {(ev.source === 'git' || ev.source === 'proposal') && (ev.added || ev.removed) ? (
                      <div style={{ fontSize: 10.5, marginTop: 2, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        <span style={{ color: 'rgb(var(--color-green-rgb))' }}>+{ev.added ?? 0}</span>
                        <span style={{ color: 'rgb(var(--color-red-rgb))' }}>-{ev.removed ?? 0}</span>
                        {ev.user_modified && (
                          <span style={{ color: 'var(--color-lavender)' }}>
                            내 수정 +{ev.user_edit_stats?.added ?? 0}/-{ev.user_edit_stats?.removed ?? 0}
                          </span>
                        )}
                      </div>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', minHeight: 0, background: 'var(--bg-primary)' }}>
            {audit && (
              <div className="audit-banner">
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  <span className={`chip ${audit.status === 'rejected' ? 'warn' : audit.user_modified ? 'accent' : 'ok'}`}>
                    {audit.status === 'rejected'
                      ? '거절됨'
                      : audit.user_modified
                        ? '사용자 수정 반영'
                        : audit.decided_by === 'auto'
                          ? '저위험 자동 승인'
                          : '직접 수락'}
                  </span>
                  <span className="chip">출처: {audit.source || 'mcp'}</span>
                  <span className="chip">판단자: {audit.decided_by === 'auto' ? '자동 워커' : '사용자'}</span>
                  {audit.user_modified && (
                    <span className="chip accent">
                      AI→최종 +{audit.user_edit_stats.added}/-{audit.user_edit_stats.removed}
                    </span>
                  )}
                </div>
                {audit.reason && <div className="audit-banner-line"><strong>AI 제안 사유:</strong> {audit.reason}</div>}
                {audit.resolution_note && <div className="audit-banner-line"><strong>판단 메모:</strong> {audit.resolution_note}</div>}
              </div>
            )}

            <div style={{ flex: 1, overflow: 'auto', fontFamily: 'var(--font-mono)', fontSize: 12 }}>
              {loading && (
                <div style={{ padding: 24, color: 'var(--text-faint)', textAlign: 'center' }}>변경점을 계산 중...</div>
              )}
              {!loading && diff && view === 'diff' && renderDiffRows(diff.diff_lines, '현재 본문과 완전히 동일합니다 (변경된 줄 없음).')}
              {!loading && audit && view === 'user-diff' && renderDiffRows(audit.user_edit_diff_lines, 'AI 제안 원안과 최종 반영본이 동일합니다.')}
              {!loading && audit && view === 'ai-diff' && renderDiffRows(audit.ai_diff_lines, '기존 본문과 AI 제안 원안이 동일합니다.')}
              {!loading && audit && view === 'net-diff' && renderDiffRows(audit.net_diff_lines, '기존 본문과 최종 반영본이 동일합니다.')}
              {!loading && diff && view === 'full' && (
                <pre style={{ padding: 14, whiteSpace: 'pre-wrap', lineHeight: 1.55, color: 'var(--text-normal)' }}>
                  {diff.snapshot_content}
                </pre>
              )}
            </div>

            <div style={{ padding: '10px 14px', borderTop: '1px solid var(--border-subtle)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: 'var(--bg-secondary)' }}>
              <span style={{ fontSize: 11.5, color: 'var(--text-faint)' }}>
                {selected ? `${sourceLabel(selected)} · ${selected.date} (${selected.ref})` : ''}
              </span>
              <div style={{ display: 'flex', gap: 8 }}>
                <button className="ui-btn" onClick={() => setTimelineTarget(null)}>닫기</button>
                <button className="ui-btn primary" disabled={!diff} onClick={() => void restore()}>
                  <RotateCcw size={13} />
                  이 시점으로 복원
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
