import { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, FileWarning, Unlink, X } from 'lucide-react';
import { api } from '../../api/client';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';
import type { LintReport } from '../../types/vault';

export function LintModal() {
  const { tx } = useI18n();
  const { modal, setModal, openFile, openWikilink } = useWorkspace();
  const [report, setReport] = useState<LintReport | null>(null);
  const [tab, setTab] = useState<'broken' | 'orphans' | 'schema'>('broken');
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (modal !== 'lint') return;
    setLoading(true);
    api
      .lint()
      .then(setReport)
      .finally(() => setLoading(false));
  }, [modal]);

  if (modal !== 'lint') return null;

  return (
    <div className="modal-backdrop center" onClick={() => setModal(null)}>
      <div className="modal-card wide" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <strong style={{ fontSize: 15 }}>{tx('볼트 Lint 진단', 'Vault Lint Report')}</strong>
            {report && (
              <span className="chip">{tx(`점검 완료: ${report.total_checked}개 노트`, `Checked: ${report.total_checked} notes`)}</span>
            )}
          </div>
          <button className="icon-btn" onClick={() => setModal(null)}>
            <X size={16} />
          </button>
        </div>

        <div style={{ display: 'flex', gap: 6, padding: '8px 16px', borderBottom: '1px solid var(--border-subtle)' }}>
          <button className={`ui-btn ${tab === 'broken' ? 'primary' : ''}`} onClick={() => setTab('broken')}>
            <Unlink size={13} />
            {tx('깨진 링크', 'Broken Links')} ({report?.summary.broken_count ?? 0})
          </button>
          <button className={`ui-btn ${tab === 'orphans' ? 'primary' : ''}`} onClick={() => setTab('orphans')}>
            <FileWarning size={13} />
            {tx('고아 노트', 'Orphans')} ({report?.summary.orphan_count ?? 0})
          </button>
          <button className={`ui-btn ${tab === 'schema' ? 'primary' : ''}`} onClick={() => setTab('schema')}>
            <AlertTriangle size={13} />
            {tx('_SCHEMA.md 누락', 'Missing Schema')} ({report?.summary.schema_count ?? 0})
          </button>
        </div>

        <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {loading && <div style={{ padding: 24, textAlign: 'center', color: 'var(--text-faint)' }}>{tx('진단 중...', 'Scanning...')}</div>}

          {!loading && tab === 'broken' && report?.broken_links.map((b, i) => (
            <div key={i} className="insp-card" style={{ cursor: 'default' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <span
                  className="insp-card-title"
                  style={{ cursor: 'pointer' }}
                  onClick={() => {
                    openFile(b.source_path, { targetLine: b.line });
                    setModal(null);
                  }}
                >
                  {b.source_title} <span style={{ color: 'var(--text-faint)' }}>L{b.line}</span>
                </span>
                <button
                  className="chip warn"
                  onClick={() => {
                    void openWikilink(b.target);
                    setModal(null);
                  }}
                >
                  [[{b.target}]] {tx('생성', 'Create')}
                </button>
              </div>
              <div className="insp-card-sub">{b.context}</div>
            </div>
          ))}

          {!loading && tab === 'orphans' && report?.orphans.map((o) => (
            <div
              key={o.path}
              className="insp-card"
              onClick={() => {
                openFile(o.path);
                setModal(null);
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                <span className="insp-card-title">{o.title}</span>
                <span className="chip">{o.category}</span>
              </div>
              <div className="insp-card-sub">{o.path}</div>
            </div>
          ))}

          {!loading && tab === 'schema' && report?.schema_issues.map((s) => (
            <div
              key={s.path}
              className="insp-card"
              onClick={() => {
                openFile(s.path);
                setModal(null);
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                <span className="insp-card-title">{s.title}</span>
                <div style={{ display: 'flex', gap: 4 }}>
                  {s.missing.map((m) => (
                    <span key={m} className="chip warn">{m}</span>
                  ))}
                </div>
              </div>
              <div className="insp-card-sub">{s.path}</div>
            </div>
          ))}

          {!loading &&
            report &&
            ((tab === 'broken' && report.broken_links.length === 0) ||
              (tab === 'orphans' && report.orphans.length === 0) ||
              (tab === 'schema' && report.schema_issues.length === 0)) && (
              <div style={{ padding: 28, textAlign: 'center', color: 'rgb(var(--color-green-rgb))', display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 8 }}>
                <CheckCircle2 size={18} />
                {tx('이 항목에는 발견된 문제가 없습니다.', 'No issues found in this category.')}
              </div>
            )}
        </div>
      </div>
    </div>
  );
}
