import { useEffect, useState } from 'react';
import { GitBranch, GitCommitHorizontal, X } from 'lucide-react';
import { api } from '../../api/client';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';

export function GitCommitModal() {
  const { tx } = useI18n();
  const { modal, setModal, gitStatus, refreshGitStatus, notify } = useWorkspace();
  const [msg, setMsg] = useState('');
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (modal === 'git') {
      void refreshGitStatus();
      setMsg(`stratum snapshot ${new Date().toISOString().slice(0, 16).replace('T', ' ')}`);
    }
  }, [modal, refreshGitStatus]);

  if (modal !== 'git') return null;

  const commit = async () => {
    setSubmitting(true);
    try {
      const res = await api.gitCommit(msg);
      if (res.ok) {
        notify(`${tx('Git 커밋 완료', 'Git commit complete')}: ${res.message}`);
        await refreshGitStatus();
        setModal(null);
      } else {
        notify(`${tx('Git 커밋 실패', 'Git commit failed')}: ${res.error}`, 'error');
      }
    } catch (err) {
      notify(`${tx('Git 커밋 오류', 'Git commit error')}: ${String(err)}`, 'error');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="modal-backdrop center" onClick={() => setModal(null)}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <GitBranch size={16} />
            <strong>{tx('Git 버전 스냅샷', 'Git Version Snapshot')}</strong>
            {gitStatus?.branch && <span className="chip accent">{gitStatus.branch}</span>}
          </div>
          <button className="icon-btn" onClick={() => setModal(null)}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {gitStatus?.last_commit && (
            <div style={{ fontSize: 12, color: 'var(--text-faint)' }}>
              {tx('최근 커밋', 'Last commit')}: {gitStatus.last_commit}
            </div>
          )}

          <div>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6, color: 'var(--text-muted)' }}>
              {tx('변경 파일', 'Changed files')} ({gitStatus?.changes.length ?? 0})
            </div>
            <div style={{ maxHeight: 190, overflowY: 'auto', background: 'var(--bg-primary)', border: '1px solid var(--border-subtle)', borderRadius: 6, padding: 8, fontSize: 12, fontFamily: 'var(--font-mono)' }}>
              {gitStatus?.changes.length ? (
                gitStatus.changes.map((c, i) => (
                  <div key={i} style={{ display: 'flex', gap: 8, padding: '2px 0' }}>
                    <span style={{ color: 'var(--color-lavender)', minWidth: 20 }}>{c.status}</span>
                    <span>{c.path}</span>
                  </div>
                ))
              ) : (
                <div style={{ color: 'var(--text-faint)' }}>{tx('변경 사항 없음 (Clean)', 'Working tree clean')}</div>
              )}
            </div>
          </div>

          <div>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6, color: 'var(--text-muted)' }}>{tx('커밋 메시지', 'Commit message')}</div>
            <input
              className="ui-input"
              value={msg}
              onChange={(e) => setMsg(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && void commit()}
            />
          </div>

          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <button className="ui-btn" onClick={() => setModal(null)}>{tx('닫기', 'Close')}</button>
            <button
              className="ui-btn primary"
              disabled={submitting || !gitStatus?.is_repo}
              onClick={() => void commit()}
            >
              <GitCommitHorizontal size={14} />
              {tx('전체 스테이징 & 커밋', 'Stage All & Commit')}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
