import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ExternalLink,
  Plus,
  RefreshCw,
  Trash2,
  X,
} from 'lucide-react';
import { api } from '../../api/client';
import { openExternal } from '../../api/desktop';
import { useI18n } from '../../i18n';
import { useWorkspaceCore } from '../../state/workspaceStore';
import { isSafeHandoffLink } from '../../utils/security';
import type {
  HandoffArea,
  HandoffAssignee,
  HandoffCard,
  HandoffPriority,
  HandoffStatus,
} from '../../types/vault';

const STATUSES: HandoffStatus[] = ['대기', '에이전트 B 진행 중', '에이전트 A 진행 중', '확인 필요', '완료'];
const DEFAULT_ASSIGNEES: HandoffAssignee[] = ['에이전트 B', '에이전트 A', '사용자'];
const DEFAULT_AREAS: HandoffArea[] = ['일반', '문서·위키', '프로젝트', '자동화', '기타'];
const PRIORITIES: HandoffPriority[] = ['높음', '보통', '낮음'];

const PRIO_CLASS: Record<HandoffPriority, string> = {
  높음: 'warn',
  보통: 'accent',
  낮음: '',
};

interface CardDraft {
  id?: string;
  title: string;
  assignee: HandoffAssignee;
  status: HandoffStatus;
  area: HandoffArea;
  priority: HandoffPriority;
  summary: string;
  link: string;
  due_date: string;
  body: string;
}

const EMPTY_DRAFT: CardDraft = {
  title: '',
  assignee: '에이전트 B',
  status: '대기',
  area: '문서·위키',
  priority: '보통',
  summary: '',
  link: '',
  due_date: '',
  body: '',
};

export function HandoffKanbanPane() {
  const { tx } = useI18n();
  const { handoffVersion, refreshReviewHandoffsCount, openWikilink, requestConfirm, notify } = useWorkspaceCore();
  const [cards, setCards] = useState<HandoffCard[]>([]);
  const [schemaAreas, setSchemaAreas] = useState<string[]>(DEFAULT_AREAS);
  const [schemaAssignees, setSchemaAssignees] = useState<string[]>(DEFAULT_ASSIGNEES);
  const [handoffDir, setHandoffDir] = useState('');
  const [loading, setLoading] = useState(false);
  const [assigneeFilter, setAssigneeFilter] = useState('');
  const [areaFilter, setAreaFilter] = useState('');
  const [priorityFilter, setPriorityFilter] = useState('');
  const [draft, setDraft] = useState<CardDraft | null>(null);
  const [saving, setSaving] = useState(false);

  const loadCards = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.handoffCards();
      setCards(res.cards || []);
      setHandoffDir(res.handoff_dir || '');
      if (res.schema?.areas?.length) setSchemaAreas(res.schema.areas);
      if (res.schema?.assignees?.length) setSchemaAssignees(res.schema.assignees);
      await refreshReviewHandoffsCount();
    } catch (err) {
      notify(`핸드오프 보드 로드 실패: ${String(err)}`, 'error');
    } finally {
      setLoading(false);
    }
  }, [notify, refreshReviewHandoffsCount]);

  useEffect(() => {
    void loadCards();
  }, [loadCards, handoffVersion]);

  const areaOptions = useMemo(() => {
    const set = new Set<string>(schemaAreas);
    for (const c of cards) if (c.area) set.add(c.area);
    return Array.from(set);
  }, [schemaAreas, cards]);

  const assigneeOptions = useMemo(() => {
    const set = new Set<string>(schemaAssignees);
    for (const c of cards) if (c.assignee) set.add(c.assignee);
    return Array.from(set);
  }, [schemaAssignees, cards]);

  const filtered = useMemo(() => {
    return cards.filter((c) => {
      if (assigneeFilter && c.assignee !== assigneeFilter) return false;
      if (areaFilter && c.area !== areaFilter) return false;
      if (priorityFilter && c.priority !== priorityFilter) return false;
      return true;
    });
  }, [cards, assigneeFilter, areaFilter, priorityFilter]);

  const handleQuickMove = async (card: HandoffCard, nextStatus: HandoffStatus, nextAssignee?: HandoffAssignee) => {
    try {
      await api.handoffUpdate(card.id, {
        status: nextStatus,
        ...(nextAssignee ? { assignee: nextAssignee } : {}),
      });
      await loadCards();
      notify(`상태 변경: ${card.title} → ${nextStatus}`);
    } catch (err) {
      notify(`상태 변경 실패: ${String(err)}`, 'error');
    }
  };

  const handleSaveDraft = async () => {
    if (!draft || !draft.title.trim()) {
      notify('작업 제목을 입력하세요.', 'error');
      return;
    }
    setSaving(true);
    try {
      if (draft.id) {
        await api.handoffUpdate(draft.id, {
          title: draft.title.trim(),
          assignee: draft.assignee,
          status: draft.status,
          area: draft.area,
          priority: draft.priority,
          summary: draft.summary.trim(),
          link: draft.link.trim(),
          due_date: draft.due_date.trim(),
          body: draft.body,
        });
        notify(`카드 수정 완료: ${draft.title.trim()}`);
      } else {
        await api.handoffCreate({
          title: draft.title.trim(),
          assignee: draft.assignee,
          status: draft.status,
          area: draft.area,
          priority: draft.priority,
          summary: draft.summary.trim(),
          link: draft.link.trim(),
          due_date: draft.due_date.trim(),
          body: draft.body,
          box: 'from-gemini',
          source: 'gemini',
        });
        notify(`핸드오프 카드 생성: ${draft.title.trim()}`);
      }
      setDraft(null);
      await loadCards();
    } catch (err) {
      notify(`카드 저장 실패: ${String(err)}`, 'error');
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (cardId: string) => {
    const ok = await requestConfirm({
      title: tx('핸드오프 카드 삭제', 'Delete Handoff Card'),
      message: tx('이 카드를 영구 삭제할까요?\n삭제 후에는 되돌릴 수 없습니다.', 'Permanently delete this card? This cannot be undone.'),
      confirmLabel: tx('삭제', 'Delete'),
      danger: true,
    });
    if (!ok) return;
    try {
      await api.handoffDelete(cardId);
      setDraft(null);
      await loadCards();
      notify(tx('핸드오프 카드를 삭제했습니다.', 'Deleted handoff card.'));
    } catch (err) {
      notify(`${tx('삭제 실패', 'Delete failed')}: ${String(err)}`, 'error');
    }
  };

  const handleOpenLink = (rawLink: string) => {
    const trimmed = rawLink.trim();
    if (!trimmed) return;
    if (!isSafeHandoffLink(trimmed)) {
      notify('허용되지 않은 링크 형식입니다 (https/http 또는 [[위키링크]]만 허용).', 'error');
      return;
    }
    if (trimmed.startsWith('[[') && trimmed.endsWith(']]')) {
      openWikilink(trimmed.slice(2, -2));
      return;
    }
    void openExternal(trimmed);
  };

  return (
    <div className="kanban-root">
      <div className="kanban-header">
        <div style={{ minWidth: 0 }}>
          <div style={{ fontSize: 14, fontWeight: 700, color: 'var(--text-bright)' }}>
            {tx('멀티 에이전트 핸드오프 보드', 'Multi-Agent Handoff Board')}
          </div>
          {handoffDir && (
            <div style={{ fontSize: 11, color: 'var(--text-faint)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {tx('우체통 경로', 'Handoff dir')}: {handoffDir}
            </div>
          )}
        </div>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
          <select className="ui-input kanban-filter" value={assigneeFilter} onChange={(e) => setAssigneeFilter(e.target.value)}>
            <option value="">{tx('모든 담당', 'All Assignees')}</option>
            {assigneeOptions.map((a) => <option key={a} value={a}>{a}</option>)}
          </select>
          <select className="ui-input kanban-filter" value={areaFilter} onChange={(e) => setAreaFilter(e.target.value)}>
            <option value="">{tx('모든 영역', 'All Areas')}</option>
            {areaOptions.map((a) => <option key={a} value={a}>{a}</option>)}
          </select>
          <select className="ui-input kanban-filter" value={priorityFilter} onChange={(e) => setPriorityFilter(e.target.value)}>
            <option value="">{tx('모든 우선순위', 'All Priorities')}</option>
            {PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
          <button className="ui-btn" disabled={loading} onClick={() => void loadCards()}>
            <RefreshCw size={13} />
            새로고침
          </button>
          <button className="ui-btn primary" onClick={() => setDraft({ ...EMPTY_DRAFT })}>
            <Plus size={13} />
            새 카드
          </button>
        </div>
      </div>

      <div className="kanban-board">
        {STATUSES.map((status) => {
          const colCards = filtered.filter((c) => c.status === status);
          const isReview = status === '확인 필요';
          return (
            <div key={status} className={`kanban-col ${isReview ? 'review' : ''}`}>
              <div className="kanban-col-head">
                <span style={{ fontWeight: 700, fontSize: 12.5 }}>{status}</span>
                <span className={`chip ${isReview && colCards.length > 0 ? 'warn' : ''}`}>{colCards.length}</span>
              </div>
              <div className="kanban-col-body">
                {colCards.map((card) => (
                  <div
                    key={card.id}
                    className="kanban-card"
                    onClick={() =>
                      setDraft({
                        id: card.id,
                        title: card.title,
                        assignee: card.assignee,
                        status: card.status,
                        area: card.area,
                        priority: card.priority,
                        summary: card.summary,
                        link: card.link,
                        due_date: card.due_date,
                        body: card.body,
                      })
                    }
                  >
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, alignItems: 'center' }}>
                      <span className={`chip ${PRIO_CLASS[card.priority]}`} style={{ fontSize: 10, padding: '0 6px' }}>
                        {card.priority}
                      </span>
                      <span className="chip" style={{ fontSize: 10, padding: '0 6px' }}>{card.area}</span>
                      <span className="chip" style={{ fontSize: 10, padding: '0 6px', marginLeft: 'auto', opacity: 0.78 }}>
                        {card.box}
                      </span>
                    </div>
                    <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-bright)' }}>
                      {card.title}
                    </div>
                    {card.summary && (
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)', lineHeight: 1.4 }}>
                        {card.summary}
                      </div>
                    )}
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, fontSize: 11, color: 'var(--text-faint)' }}>
                      <span>{card.assignee}</span>
                      {card.due_date && <span>마감 {card.due_date}</span>}
                    </div>
                    {card.link && (
                      <button
                        className="chip accent"
                        style={{ alignSelf: 'flex-start', fontSize: 10.5 }}
                        onClick={(e) => {
                          e.stopPropagation();
                          handleOpenLink(card.link);
                        }}
                      >
                        <ExternalLink size={10} />
                        {card.link.length > 26 ? `${card.link.slice(0, 26)}…` : card.link}
                      </button>
                    )}
                    <div
                      style={{ display: 'flex', gap: 4, flexWrap: 'wrap', paddingTop: 4, borderTop: '1px solid var(--border-subtle)' }}
                      onClick={(e) => e.stopPropagation()}
                    >
                      <select
                        className="ui-input"
                        style={{ fontSize: 10.5, padding: '2px 4px', flex: 1 }}
                        value={card.status}
                        onChange={(e) => void handleQuickMove(card, e.target.value as HandoffStatus)}
                      >
                        {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
                      </select>
                      {card.status !== '완료' && (
                        <button
                          className="chip ok"
                          style={{ fontSize: 10 }}
                          onClick={() => void handleQuickMove(card, '완료')}
                        >
                          완료
                        </button>
                      )}
                      {card.status !== '에이전트 B 진행 중' && card.status !== '완료' && (
                        <button
                          className="chip"
                          style={{ fontSize: 10 }}
                          onClick={() => void handleQuickMove(card, '에이전트 B 진행 중', '에이전트 B')}
                        >
                          에이전트 B
                        </button>
                      )}
                    </div>
                  </div>
                ))}
                {colCards.length === 0 && (
                  <div style={{ fontSize: 11.5, color: 'var(--text-faint)', textAlign: 'center', padding: 12 }}>
                    비어 있음
                  </div>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {draft && (
        <div className="modal-backdrop center" onClick={() => setDraft(null)}>
          <div className="modal-card" style={{ width: 'min(560px, calc(100vw - 24px))' }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <strong>{draft.id ? '핸드오프 카드 편집' : '새 핸드오프 카드'}</strong>
              <button className="icon-btn" onClick={() => setDraft(null)}>
                <X size={16} />
              </button>
            </div>
            <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 10, fontSize: 12.5 }}>
              <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span>작업 제목</span>
                <input className="ui-input" value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
              </label>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span>담당</span>
                  <select className="ui-input" value={draft.assignee} onChange={(e) => setDraft({ ...draft, assignee: e.target.value as HandoffAssignee })}>
                    {assigneeOptions.map((a) => <option key={a} value={a}>{a}</option>)}
                  </select>
                </label>
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span>{tx('상태', 'Status')}</span>
                  <select className="ui-input" value={draft.status} onChange={(e) => setDraft({ ...draft, status: e.target.value as HandoffStatus })}>
                    {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
                  </select>
                </label>
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span>{tx('영역', 'Area')}</span>
                  <select className="ui-input" value={draft.area} onChange={(e) => setDraft({ ...draft, area: e.target.value as HandoffArea })}>
                    {areaOptions.map((a) => <option key={a} value={a}>{a}</option>)}
                  </select>
                </label>
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span>우선순위</span>
                  <select className="ui-input" value={draft.priority} onChange={(e) => setDraft({ ...draft, priority: e.target.value as HandoffPriority })}>
                    {PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
                  </select>
                </label>
              </div>
              <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span>한 줄 요약</span>
                <input className="ui-input" value={draft.summary} onChange={(e) => setDraft({ ...draft, summary: e.target.value })} />
              </label>
              <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', gap: 8 }}>
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span>관련 링크 (URL 또는 [[위키링크]])</span>
                  <input className="ui-input" value={draft.link} onChange={(e) => setDraft({ ...draft, link: e.target.value })} />
                </label>
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span>마감일</span>
                  <input className="ui-input" type="date" value={draft.due_date} onChange={(e) => setDraft({ ...draft, due_date: e.target.value })} />
                </label>
              </div>
              <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span>상세 메모 / 바톤 터치 기록 (Markdown)</span>
                <textarea className="ui-input" rows={4} value={draft.body} onChange={(e) => setDraft({ ...draft, body: e.target.value })} />
              </label>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 4 }}>
                {draft.id ? (
                  <button className="ui-btn" onClick={() => void handleDelete(draft.id!)}>
                    <Trash2 size={13} />
                    삭제
                  </button>
                ) : (
                  <span />
                )}
                <div style={{ display: 'flex', gap: 8 }}>
                  <button className="ui-btn" onClick={() => setDraft(null)}>취소</button>
                  <button className="ui-btn primary" disabled={saving} onClick={() => void handleSaveDraft()}>
                    저장
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
