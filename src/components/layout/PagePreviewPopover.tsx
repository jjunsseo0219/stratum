import { useEffect, useState } from 'react';
import { api } from '../../api/client';
import { useNoteBuffers, useWorkspaceCore } from '../../state/workspaceStore';
import type { NoteDetail } from '../../types/vault';
import { resolveVaultFile } from '../../utils/markdown';

export function PagePreviewPopover() {
  const { hoverPreview, setHoverPreview, cancelCloseHoverPreview, files, openFile } = useWorkspaceCore();
  const buffers = useNoteBuffers();
  const [note, setNote] = useState<NoteDetail | null>(null);

  useEffect(() => {
    if (!hoverPreview) {
      setNote(null);
      return;
    }
    const target = hoverPreview.target.split('|')[0].split('#')[0].trim();
    const match = resolveVaultFile(target, files);
    if (!match || match.kind !== 'markdown') {
      setNote(null);
      return;
    }
    const cached = buffers[match.path]?.detail;
    if (cached) {
      setNote(cached);
      return;
    }
    let alive = true;
    api
      .readNote(match.path, { preview: true })
      .then((d) => {
        if (alive) setNote(d);
      })
      .catch(() => {
        if (alive) setNote(null);
      });
    return () => {
      alive = false;
    };
  }, [hoverPreview, files, buffers]);

  if (!hoverPreview || !note) return null;

  const left = Math.min(window.innerWidth - 380, Math.max(12, hoverPreview.x + 12));
  const top = Math.min(window.innerHeight - 280, Math.max(12, hoverPreview.y + 14));

  return (
    <div
      className="preview-popover"
      style={{ left, top }}
      onMouseEnter={() => cancelCloseHoverPreview()}
      onMouseLeave={() => setHoverPreview(null)}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <strong
          style={{ fontSize: 13.5, color: 'var(--text-bright)', cursor: 'pointer' }}
          onClick={() => {
            openFile(note.path);
            setHoverPreview(null);
          }}
        >
          {note.title}
        </strong>
        <span className="chip accent">{note.category}</span>
      </div>
      {note.tags.length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
          {note.tags.slice(0, 5).map((t) => (
            <span key={t} className="chip">#{t}</span>
          ))}
        </div>
      )}
      <div className="preview-popover-body">{note.body.slice(0, 550)}</div>
    </div>
  );
}
