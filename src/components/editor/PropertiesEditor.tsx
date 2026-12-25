import { useEffect, useState } from 'react';
import { AlertTriangle, ChevronDown, ChevronRight, Plus, Trash2 } from 'lucide-react';
import { useI18n } from '../../i18n';

interface PropertiesEditorProps {
  frontmatter: Record<string, unknown>;
  schemaIssues: string[];
  onChange: (next: Record<string, unknown>) => void;
}

const ISSUE_LABEL: Record<string, { ko: string; en: string; key?: string }> = {
  missing_title: { ko: '제목(title)', en: 'title', key: 'title' },
  missing_category: { ko: '분류(category)', en: 'category', key: 'category' },
  missing_tags: { ko: '태그(tags)', en: 'tags', key: 'tags' },
  missing_abstract: { ko: '요약(ABSTRACT)', en: 'abstract' },
};

function tagsToDraft(val: unknown): string {
  if (Array.isArray(val)) return val.map((v) => String(v).trim()).filter(Boolean).join(', ');
  if (val == null) return '';
  return String(val);
}

export function PropertiesEditor({ frontmatter, schemaIssues, onChange }: PropertiesEditorProps) {
  const { tx } = useI18n();
  const [open, setOpen] = useState(true);
  const [newKey, setNewKey] = useState('');
  const [tagsDraft, setTagsDraft] = useState(() => tagsToDraft(frontmatter.tags));
  const [tagsFocused, setTagsFocused] = useState(false);

  const externalTagsKey = tagsToDraft(frontmatter.tags);
  useEffect(() => {
    if (!tagsFocused) {
      setTagsDraft(externalTagsKey);
    }
  }, [externalTagsKey, tagsFocused]);

  const entries = Object.entries(frontmatter);

  const commitTags = (rawVal: string) => {
    const parsed = rawVal
      .split(',')
      .map((t) => t.trim())
      .filter(Boolean);
    onChange({ ...frontmatter, tags: parsed });
    setTagsDraft(parsed.join(', '));
  };

  const updateField = (key: string, rawVal: string) => {
    if (key === 'tags') {
      // Keep raw draft untouched while typing so trailing commas and spaces never vanish
      setTagsDraft(rawVal);
      return;
    }
    onChange({ ...frontmatter, [key]: rawVal });
  };

  const removeField = (key: string) => {
    const next = { ...frontmatter };
    delete next[key];
    onChange(next);
  };

  const addField = () => {
    const k = newKey.trim();
    if (!k || k in frontmatter) return;
    onChange({ ...frontmatter, [k]: k === 'tags' ? [] : '' });
    setNewKey('');
  };

  const fillMissingFields = () => {
    const next = { ...frontmatter };
    let changed = false;
    for (const iss of schemaIssues) {
      const k = ISSUE_LABEL[iss]?.key;
      if (k && !(k in next)) {
        next[k] = k === 'tags' ? [] : '';
        changed = true;
      }
    }
    if (changed) onChange(next);
  };

  const missingLabels = schemaIssues.map((iss) => {
    const meta = ISSUE_LABEL[iss];
    return meta ? tx(meta.ko, meta.en) : iss;
  });
  const canAutoAdd = schemaIssues.some((iss) => Boolean(ISSUE_LABEL[iss]?.key && !(ISSUE_LABEL[iss]!.key! in frontmatter)));

  return (
    <div className="props-box">
      <div className="props-header" onClick={() => setOpen(!open)}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          <span>{tx('속성 (Properties)', 'Properties')}</span>
          <span style={{ color: 'var(--text-faint)', fontWeight: 400 }}>{entries.length}</span>
        </div>
        <div style={{ display: 'flex', gap: 4 }}>
          {schemaIssues.length === 0 ? (
            <span className="chip ok">{tx('기본 속성 완료', 'All properties set')}</span>
          ) : (
            <span
              className="chip warn"
              title={`${tx('누락 항목', 'Missing')}: ${missingLabels.join(', ')}`}
            >
              {tx(`속성 누락 ${schemaIssues.length}`, `${schemaIssues.length} missing`)}
            </span>
          )}
        </div>
      </div>

      {open && (
        <div className="props-grid">
          {schemaIssues.length > 0 && (
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 8,
                padding: '5px 8px',
                borderRadius: 6,
                background: 'rgba(var(--color-orange-rgb), 0.1)',
                fontSize: 11.5,
                color: 'rgb(var(--color-orange-rgb))',
              }}
            >
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                <AlertTriangle size={12} />
                {tx('누락', 'Missing')}: {missingLabels.join(', ')}
              </span>
              {canAutoAdd && (
                <button
                  type="button"
                  className="chip warn"
                  style={{ cursor: 'pointer' }}
                  onClick={fillMissingFields}
                >
                  {tx('빈 속성 추가', 'Add fields')}
                </button>
              )}
            </div>
          )}

          {entries.map(([k, v]) => {
            const isTags = k === 'tags';
            const displayVal = isTags
              ? tagsDraft
              : Array.isArray(v)
                ? v.join(', ')
                : v == null
                  ? ''
                  : String(v);
            return (
              <div key={k} className="props-row">
                <span className="props-key" title={k}>{k}</span>
                <input
                  className="props-val-input"
                  value={displayVal}
                  placeholder={isTags ? tx('쉼표로 구분해 입력 (예: 기획, 회의)', 'Comma-separated (e.g. plan, meeting)') : tx('값 입력...', 'Enter value...')}
                  onFocus={isTags ? () => setTagsFocused(true) : undefined}
                  onBlur={
                    isTags
                      ? () => {
                          setTagsFocused(false);
                          commitTags(tagsDraft);
                        }
                      : undefined
                  }
                  onKeyDown={
                    isTags
                      ? (e) => {
                          if (e.key === 'Enter') {
                            e.preventDefault();
                            commitTags(tagsDraft);
                            (e.currentTarget as HTMLInputElement).blur();
                          }
                        }
                      : undefined
                  }
                  onChange={(e) => updateField(k, e.target.value)}
                />
                <button className="pane-tab-close" title={tx('속성 삭제', 'Remove property')} onClick={() => removeField(k)}>
                  <Trash2 size={12} />
                </button>
              </div>
            );
          })}
          <div style={{ display: 'flex', gap: 6, marginTop: 4 }}>
            <input
              className="ui-input"
              style={{ padding: '4px 8px', fontSize: 12 }}
              placeholder={tx('새 속성 키 추가 (예: status, aliases)...', 'Add property key (e.g. status, aliases)...')}
              value={newKey}
              onChange={(e) => setNewKey(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && addField()}
            />
            <button className="ui-btn" style={{ padding: '4px 8px' }} onClick={addField}>
              <Plus size={12} />
              {tx('추가', 'Add')}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
