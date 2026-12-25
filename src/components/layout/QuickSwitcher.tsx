import { useEffect, useMemo, useState } from 'react';
import { FileText, Image as ImageIcon } from 'lucide-react';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';
import { fuzzyScore } from '../../utils/markdown';

export function QuickSwitcher() {
  const { tx } = useI18n();
  const { modal, setModal, files, openFile, setLeftOpen, setLeftMode, setSearchSeedQuery } = useWorkspace();
  const [query, setQuery] = useState('');
  const [sel, setSel] = useState(0);

  useEffect(() => {
    if (modal === 'switcher') {
      setQuery('');
      setSel(0);
    }
  }, [modal]);

  useEffect(() => {
    if (modal === 'switcher') {
      document.querySelector('.modal-body .palette-item.selected')?.scrollIntoView({ block: 'nearest' });
    }
  }, [modal, sel]);

  const ranked = useMemo(() => {
    if (modal !== 'switcher') return [];
    const q = query.trim();
    return files
      .map((f) => ({
        file: f,
        score: q ? Math.max(fuzzyScore(q, f.stem) * 1.4, fuzzyScore(q, f.path)) : f.mtime / 1e12,
      }))
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score)
      .slice(0, 24)
      .map((x) => x.file);
  }, [files, modal, query]);

  if (modal !== 'switcher') return null;

  const choose = (index: number, split = false) => {
    const f = ranked[index];
    if (!f) {
      if (query.trim()) {
        setLeftOpen(true);
        setLeftMode('search');
        setSearchSeedQuery(query.trim());
        setModal(null);
      }
      return;
    }
    openFile(f.path, split ? { split: 'row' } : undefined);
    setModal(null);
  };

  return (
    <div className="modal-backdrop" onClick={() => setModal(null)}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <input
            autoFocus
            className="ui-input"
            placeholder={tx('노트·PDF·이미지 빠르게 열기... (Ctrl+Enter: 분할 열기)', 'Quick open note, PDF, or image... (Ctrl+Enter: split)')}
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
                choose(sel, e.ctrlKey || e.metaKey);
              } else if (e.key === 'Escape') {
                setModal(null);
              }
            }}
          />
        </div>
        <div className="modal-body" style={{ padding: '6px' }}>
          {ranked.map((f, i) => (
            <div
              key={f.path}
              className={`palette-item ${i === sel ? 'selected' : ''}`}
              onMouseEnter={() => setSel(i)}
              onClick={(e) => choose(i, e.ctrlKey || e.metaKey)}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                {f.kind === 'markdown' ? (
                  <FileText size={14} />
                ) : f.kind === 'image' ? (
                  <ImageIcon size={14} />
                ) : (
                  <span className="tree-kind-badge">PDF</span>
                )}
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {f.kind === 'markdown' ? f.stem : f.name}
                </span>
              </div>
              <span style={{ fontSize: 11.5, color: 'var(--text-faint)', whiteSpace: 'nowrap' }}>{f.category}</span>
            </div>
          ))}
          {ranked.length === 0 && (
            <div className="palette-item" onClick={() => choose(0)}>
              <span>{tx(`“${query}” 하이브리드 시맨틱 검색으로 이동`, `Search “${query}” with hybrid semantic search`)}</span>
              <span className="palette-shortcut">Enter</span>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
