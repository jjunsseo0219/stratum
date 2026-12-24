import { useState } from 'react';
import { ChevronDown, ChevronRight, Plus, Trash2 } from 'lucide-react';

interface PropertiesEditorProps {
  frontmatter: Record<string, unknown>;
  schemaIssues: string[];
  onChange: (next: Record<string, unknown>) => void;
}

export function PropertiesEditor({ frontmatter, schemaIssues, onChange }: PropertiesEditorProps) {
  const [open, setOpen] = useState(true);
  const [newKey, setNewKey] = useState('');

  const entries = Object.entries(frontmatter);

  const updateField = (key: string, rawVal: string) => {
    const next = { ...frontmatter };
    if (key === 'tags') {
      next[key] = rawVal
        .split(',')
        .map((t) => t.trim())
        .filter(Boolean);
    } else {
      next[key] = rawVal;
    }
    onChange(next);
  };

  const removeField = (key: string) => {
    const next = { ...frontmatter };
    delete next[key];
    onChange(next);
  };

  const addField = () => {
    const k = newKey.trim();
    if (!k || k in frontmatter) return;
    onChange({ ...frontmatter, [k]: '' });
    setNewKey('');
  };

  return (
    <div className="props-box">
      <div className="props-header" onClick={() => setOpen(!open)}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          <span>속성 (Properties)</span>
          <span style={{ color: 'var(--text-faint)', fontWeight: 400 }}>{entries.length}</span>
        </div>
        <div style={{ display: 'flex', gap: 4 }}>
          {schemaIssues.length === 0 ? (
            <span className="chip ok">_SCHEMA 준수</span>
          ) : (
            <span className="chip warn">누락 {schemaIssues.length}</span>
          )}
        </div>
      </div>

      {open && (
        <div className="props-grid">
          {entries.map(([k, v]) => {
            const displayVal = Array.isArray(v) ? v.join(', ') : v == null ? '' : String(v);
            return (
              <div key={k} className="props-row">
                <span className="props-key" title={k}>{k}</span>
                <input
                  className="props-val-input"
                  value={displayVal}
                  placeholder={k === 'tags' ? '태그1, 태그2' : '값 입력...'}
                  onChange={(e) => updateField(k, e.target.value)}
                />
                <button className="pane-tab-close" title="속성 삭제" onClick={() => removeField(k)}>
                  <Trash2 size={12} />
                </button>
              </div>
            );
          })}
          <div style={{ display: 'flex', gap: 6, marginTop: 4 }}>
            <input
              className="ui-input"
              style={{ padding: '4px 8px', fontSize: 12 }}
              placeholder="새 속성 키 추가 (예: status, aliases)..."
              value={newKey}
              onChange={(e) => setNewKey(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && addField()}
            />
            <button className="ui-btn" style={{ padding: '4px 8px' }} onClick={addField}>
              <Plus size={12} />
              추가
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
