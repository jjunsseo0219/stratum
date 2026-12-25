import { useEffect, useState } from 'react';
import { History, RotateCcw, X } from 'lucide-react';
import { api } from '../../api/client';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';
import type { RecoverySnapshotFull, RecoverySnapshotMeta } from '../../types/vault';

export function RecoveryModal() {
  const { tx } = useI18n();
  const { modal, setModal, activeNotePath, loadNote, requestConfirm, notify } = useWorkspace();
  const [list, setList] = useState<RecoverySnapshotMeta[]>([]);
  const [selected, setSelected] = useState<RecoverySnapshotFull | null>(null);

  useEffect(() => {
    if (modal !== 'recovery' || !activeNotePath) return;
    setSelected(null);
    api
      .recoveryList(activeNotePath)
      .then((res) => {
        setList(res.snapshots);
        if (res.snapshots[0]) {
          void api.recoveryRead(res.snapshots[0].id).then(setSelected);
        }
      })
      .catch(() => setList([]));
  }, [modal, activeNotePath]);

  if (modal !== 'recovery') return null;

  const restore = async () => {
    if (!activeNotePath || !selected) return;
    const ok = await requestConfirm({
      title: tx('스냅샷 복원', 'Restore Snapshot'),
      message: tx(
        `현재 노트를 ${selected.timestamp_str} 시점으로 덮어쓸까요?\n(현재 본문도 새 스냅샷으로 자동 백업됩니다.)`,
        `Overwrite active note with snapshot from ${selected.timestamp_str}?\n(Current content is also backed up.)`
      ),
      confirmLabel: tx('복원', 'Restore'),
    });
    if (!ok) return;
    try {
      await api.recoveryRestore(activeNotePath, selected.id);
      await loadNote(activeNotePath, true);
      notify(`${tx('스냅샷 복원 완료', 'Snapshot restored')} (${selected.timestamp_str})`);
      setModal(null);
    } catch (err) {
      notify(`${tx('복원 실패', 'Restore failed')}: ${String(err)}`, 'error');
    }
  };

  return (
    <div className="modal-backdrop center" onClick={() => setModal(null)}>
      <div className="modal-card wide" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <History size={16} />
            <strong>{tx('File Recovery 스냅샷', 'File Recovery Snapshots')}</strong>
            <span className="chip">{activeNotePath || tx('열린 노트 없음', 'No active note')}</span>
          </div>
          <button className="icon-btn" onClick={() => setModal(null)}>
            <X size={16} />
          </button>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '240px 1fr', minHeight: 360, maxHeight: '62vh' }}>
          <div style={{ borderRight: '1px solid var(--border-subtle)', overflowY: 'auto', padding: 8, display: 'flex', flexDirection: 'column', gap: 4 }}>
            {list.length === 0 && (
              <div style={{ fontSize: 12.5, color: 'var(--text-faint)', padding: 12 }}>
                {tx('저장된 스냅샷이 아직 없습니다.', 'No snapshots saved yet.')}
              </div>
            )}
            {list.map((s) => (
              <div
                key={s.id}
                className={`palette-item ${selected?.id === s.id ? 'selected' : ''}`}
                style={{ flexDirection: 'column', alignItems: 'flex-start', gap: 2 }}
                onClick={() => void api.recoveryRead(s.id).then(setSelected)}
              >
                <span style={{ fontSize: 12.5, fontWeight: 600 }}>{s.timestamp_str}</span>
                <span style={{ fontSize: 11, color: 'var(--text-faint)' }}>{s.size.toLocaleString()} bytes</span>
              </div>
            ))}
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', minHeight: 0 }}>
            <div style={{ flex: 1, overflowY: 'auto', padding: 12, fontFamily: 'var(--font-mono)', fontSize: 12, whiteSpace: 'pre-wrap', background: 'var(--bg-primary)' }}>
              {selected ? selected.content : tx('왼쪽에서 시점을 선택하세요.', 'Select a snapshot on the left.')}
            </div>
            <div style={{ padding: 10, borderTop: '1px solid var(--border-subtle)', display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button className="ui-btn" onClick={() => setModal(null)}>{tx('닫기', 'Close')}</button>
              <button className="ui-btn primary" disabled={!selected} onClick={() => void restore()}>
                <RotateCcw size={13} />
                {tx('이 시점으로 복원', 'Restore Snapshot')}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
