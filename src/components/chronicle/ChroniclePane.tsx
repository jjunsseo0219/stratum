import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  FileText,
  History,
  RefreshCw,
  Sparkles,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import { api } from '../../api/client';
import { useI18n } from '../../i18n';
import { useWorkspaceCore } from '../../state/workspaceStore';
import type { ChronicleResponse, ChronicleSource } from '../../types/vault';

const PERIOD_OPTIONS: { id: string; label: string }[] = [
  { id: 'all', label: '전체' },
  { id: 'year', label: '올해' },
  { id: 'quarter', label: '이번 분기' },
  { id: '90d', label: '최근 90일' },
  { id: '30d', label: '최근 30일' },
];

const CATEGORY_OPTIONS_FALLBACK = ['전체'];

const SOURCE_OPTIONS: { id: 'all' | ChronicleSource; label: string }[] = [
  { id: 'all', label: '전체 출처' },
  { id: 'changelog', label: '변경 이력' },
  { id: 'proposal_audit', label: '제안 판단' },
  { id: 'wiki_log', label: '위키 로그' },
  { id: 'past', label: 'past/' },
  { id: 'git_timeline', label: 'Git/3D' },
];

const SOURCE_LABEL: Record<ChronicleSource, string> = {
  changelog: '변경 이력',
  proposal_audit: '제안 판단',
  wiki_log: '위키 로그',
  past: 'past/',
  git_timeline: 'Git/3D',
};

const CATEGORY_PALETTE = [
  '#e09145',
  '#f4c38d',
  '#d6d3d1',
  '#a8a29e',
  '#9c826b',
  '#8e9aaf',
  '#7fa99b',
];

function getCategoryColor(category: string): string {
  if (!category || category === '기타' || category === 'General') {
    return '#78716c';
  }
  let sum = 0;
  for (let i = 0; i < category.length; i += 1) {
    sum += category.charCodeAt(i);
  }
  return CATEGORY_PALETTE[sum % CATEGORY_PALETTE.length];
}

export function ChroniclePane() {
  const { tx } = useI18n();
  const { openFile, refreshTree, notify, config } = useWorkspaceCore();
  const categoryOptions = useMemo(
    () => (config?.categories?.length ? ['전체', ...config.categories, '기타'] : CATEGORY_OPTIONS_FALLBACK),
    [config?.categories]
  );

  const [period, setPeriod] = useState('all');
  const [category, setCategory] = useState('전체');
  const [sourceFilter, setSourceFilter] = useState<'all' | ChronicleSource>('all');
  const [includeLint, setIncludeLint] = useState(false);
  const [searchText, setSearchText] = useState('');
  const [data, setData] = useState<ChronicleResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [generating, setGenerating] = useState(false);

  const fetchChronicle = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.chronicle({
        period,
        category: category === '전체' ? '' : category,
        include_lint: includeLint,
        limit: 300,
      });
      setData(res);
    } catch (err) {
      notify(`의사결정 연대기 로드 실패: ${String(err)}`, 'error');
    } finally {
      setLoading(false);
    }
  }, [period, category, includeLint, notify]);

  useEffect(() => {
    void fetchChronicle();
  }, [fetchChronicle]);

  const handleGenerateRetro = async () => {
    setGenerating(true);
    try {
      const res = await api.chronicleRetrospective({
        period,
        category: category === '전체' ? '' : category,
        include_lint: includeLint,
        save_to_vault: true,
      });
      await refreshTree();
      if (res.saved_path) {
        openFile(res.saved_path);
        notify(`회고 리포트 저장 및 열기 완료: ${res.saved_path}`);
      }
    } catch (err) {
      notify(`회고 리포트 생성 실패: ${String(err)}`, 'error');
    } finally {
      setGenerating(false);
    }
  };

  const filteredEvents = useMemo(() => {
    if (!data) return [];
    const q = searchText.trim().toLowerCase();
    return data.events.filter((ev) => {
      if (sourceFilter !== 'all' && ev.source !== sourceFilter) return false;
      if (!q) return true;
      return (
        ev.title.toLowerCase().includes(q) ||
        ev.summary.toLowerCase().includes(q) ||
        ev.path.toLowerCase().includes(q) ||
        ev.category.toLowerCase().includes(q)
      );
    });
  }, [data, sourceFilter, searchText]);

  const groupedByDate = useMemo(() => {
    const map = new Map<string, typeof filteredEvents>();
    for (const ev of filteredEvents) {
      const arr = map.get(ev.date) || [];
      arr.push(ev);
      map.set(ev.date, arr);
    }
    return Array.from(map.entries());
  }, [filteredEvents]);

  const maxMonthlyTotal = useMemo(() => {
    if (!data?.monthly_trends.length) return 1;
    return Math.max(1, ...data.monthly_trends.map((m) => m.total_events));
  }, [data]);

  const summary = data?.summary;
  const shifts = data?.interest_shifts;

  return (
    <div className="chronicle-root">
      <div className="chronicle-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <History size={16} style={{ color: 'var(--color-lavender)' }} />
          <strong style={{ fontSize: 14.5 }}>의사결정 연대기 (Chronicle)</strong>
          {summary?.period_label && <span className="chip accent">{summary.period_label}</span>}
          <div className="md-mode-seg">
            {PERIOD_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                className={`md-mode-btn ${period === opt.id ? 'active' : ''}`}
                onClick={() => setPeriod(opt.id)}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <select
            className="ui-input kanban-filter"
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            title="카테고리 필터"
          >
            {categoryOptions.map((c) => (
              <option key={c} value={c}>
                {c === '전체' ? tx('전체', 'All') : c}
              </option>
            ))}
          </select>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          <label style={{ display: 'flex', alignItems: 'center', gap: 4, fontSize: 11.5, color: 'var(--text-muted)' }}>
            <input
              type="checkbox"
              checked={includeLint}
              onChange={(e) => setIncludeLint(e.target.checked)}
            />
            {tx('점검 로그 포함', 'Include health logs')}
          </label>
          <button className="ui-btn" disabled={loading} onClick={() => void fetchChronicle()}>
            <RefreshCw size={13} />
            {tx('새로고침', 'Refresh')}
          </button>
          <button
            className="ui-btn primary"
            disabled={generating || !data}
            onClick={() => void handleGenerateRetro()}
          >
            <Sparkles size={13} />
            {generating ? tx('생성 중…', 'Generating…') : tx('회고 노트 생성 및 저장', 'Generate Retrospective Note')}
          </button>
        </div>
      </div>

      <div className="chronicle-body">
        {/* KPI Strip */}
        <div className="chronicle-kpi-grid">
          <div className="chronicle-kpi">
            <span className="chronicle-kpi-label">{tx('총 타임라인 이벤트', 'Total Timeline Events')}</span>
            <strong className="chronicle-kpi-value">{summary?.total_events ?? 0}</strong>
            <span className="chronicle-kpi-sub">
              {tx('로그', 'Log')} {summary?.wiki_log_count ?? 0} · Git {summary?.git_event_count ?? 0}
            </span>
          </div>
          <div className="chronicle-kpi">
            <span className="chronicle-kpi-label">{tx('의사결정 · 변경 이력', 'Decisions & Changes')}</span>
            <strong className="chronicle-kpi-value">{summary?.decision_count ?? 0}</strong>
            <span className="chronicle-kpi-sub">
              {tx('변경', 'Changelog')} {summary?.changelog_count ?? 0} · {tx('제안', 'Audit')} {summary?.proposal_audit_count ?? 0}
            </span>
          </div>
          <div className="chronicle-kpi">
            <span className="chronicle-kpi-label">{tx('진화한 문서', 'Evolved Notes')}</span>
            <strong className="chronicle-kpi-value">{summary?.active_notes_count ?? 0}</strong>
            <span className="chronicle-kpi-sub">{tx('개정/버전 추적 문서', 'Revision-tracked notes')}</span>
          </div>
          <div className="chronicle-kpi">
            <span className="chronicle-kpi-label">{tx('past/ 스냅샷', 'past/ Snapshots')}</span>
            <strong className="chronicle-kpi-value">{summary?.past_snapshot_count ?? 0}</strong>
            <span className="chronicle-kpi-sub">
              {(summary?.lint_skipped ?? 0) > 0
                ? tx(`점검 로그 ${summary?.lint_skipped}건 숨김`, `${summary?.lint_skipped} health logs hidden`)
                : tx('아카이브 보관본', 'Archived revisions')}
            </span>
          </div>
        </div>

        {/* Insights 2-column */}
        <div className="chronicle-insights-grid">
          <section className="chronicle-panel">
            <div className="chronicle-panel-head">
              <strong>{tx('월별 관심사 변화 추이', 'Monthly Interest Shifts')}</strong>
              {shifts?.compared && (
                <span style={{ fontSize: 11, color: 'var(--text-faint)' }}>
                  {shifts.early_label} → {shifts.late_label}
                </span>
              )}
            </div>
            {(data?.monthly_trends.length ?? 0) === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--text-faint)' }}>표시할 월별 데이터가 없습니다.</div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                {data!.monthly_trends.map((m) => {
                  const pct = Math.max(4, (m.total_events / maxMonthlyTotal) * 100);
                  return (
                    <div key={m.month} className="chronicle-month-row">
                      <span className="chronicle-month-label">{m.month}</span>
                      <div className="chronicle-bar-track">
                        <div className="chronicle-bar-stack" style={{ width: `${pct}%` }}>
                          {Object.entries(m.by_category).map(([cat, cnt]) => (
                            <span
                              key={cat}
                              title={`${cat}: ${cnt}건`}
                              style={{
                                flex: cnt,
                                background: getCategoryColor(cat),
                                height: '100%',
                              }}
                            />
                          ))}
                        </div>
                      </div>
                      <span className="chronicle-month-count">{m.total_events}</span>
                    </div>
                  );
                })}
              </div>
            )}

            {shifts?.compared && (
              <div className="chronicle-shifts-row">
                {shifts.rising_categories.slice(0, 3).map((c) => (
                  <span key={`up-${c.category}`} className="chip ok">
                    <TrendingUp size={11} />
                    {c.category} +{c.delta_pct}%p
                  </span>
                ))}
                {shifts.cooling_categories.slice(0, 2).map((c) => (
                  <span key={`dn-${c.category}`} className="chip warn">
                    <TrendingDown size={11} />
                    {c.category} {c.delta_pct}%p
                  </span>
                ))}
                {shifts.rising_tags.slice(0, 3).map((t) => (
                  <span key={`tup-${t.tag}`} className="chip accent">
                    #{t.tag} +{t.delta}
                  </span>
                ))}
              </div>
            )}
          </section>

          <section className="chronicle-panel">
            <div className="chronicle-panel-head">
              <strong>가장 많이 진화한 문서</strong>
              <span style={{ fontSize: 11, color: 'var(--text-faint)' }}>클릭 시 즉시 열기</span>
            </div>
            {(data?.top_evolved_notes.length ?? 0) === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--text-faint)' }}>해당 기간에 진화 문서가 없습니다.</div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                {data!.top_evolved_notes.map((n) => (
                  <button
                    key={n.path}
                    className="chronicle-evolved-item"
                    onClick={() => openFile(n.path)}
                    title={n.path}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, width: '100%' }}>
                      <FileText size={12} style={{ color: getCategoryColor(n.category), flexShrink: 0 }} />
                      <span className="chronicle-evolved-title">{n.title}</span>
                      <span className="chip accent" style={{ fontSize: 10, padding: '0 6px', flexShrink: 0 }}>
                        {n.revision_count}회
                      </span>
                    </div>
                    <div className="chronicle-evolved-sub">
                      {n.latest_date} · {n.latest_reason || n.category}
                    </div>
                  </button>
                ))}
              </div>
            )}
          </section>
        </div>

        {/* Timeline Controls & List */}
        <section className="chronicle-panel" style={{ gap: 10 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <div className="md-mode-seg">
              {SOURCE_OPTIONS.map((opt) => (
                <button
                  key={opt.id}
                  className={`md-mode-btn ${sourceFilter === opt.id ? 'active' : ''}`}
                  onClick={() => setSourceFilter(opt.id)}
                >
                  {opt.label}
                </button>
              ))}
            </div>
            <input
              className="ui-input"
              style={{ maxWidth: 260, fontSize: 12, padding: '4px 8px' }}
              placeholder="사유·문서명 검색..."
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
            />
          </div>

          {loading && !data && (
            <div style={{ padding: 20, textAlign: 'center', fontSize: 12.5, color: 'var(--text-faint)' }}>
              연대기 데이터를 집계하는 중...
            </div>
          )}

          {!loading && groupedByDate.length === 0 && (
            <div style={{ padding: 20, textAlign: 'center', fontSize: 12.5, color: 'var(--text-faint)' }}>
              조건에 해당하는 연대기 기록이 없습니다.
            </div>
          )}

          <div className="chronicle-timeline">
            {groupedByDate.map(([d, list]) => (
              <div key={d} className="chronicle-day-group">
                <div className="chronicle-day-label">{d}</div>
                <div className="chronicle-day-items">
                  {list.map((ev) => (
                    <div
                      key={ev.id}
                      className={`chronicle-event-card ${ev.is_decision ? 'decision' : ''}`}
                      onClick={() => ev.path && openFile(ev.path)}
                      title={ev.path}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                        <span
                          className="chronicle-cat-dot"
                          style={{ background: ev.color || getCategoryColor(ev.category) }}
                        />
                        <span className={`chip ${ev.source === 'changelog' ? 'accent' : ev.source === 'past' ? 'warn' : ''}`} style={{ fontSize: 10, padding: '0 6px' }}>
                          {SOURCE_LABEL[ev.source] || ev.source}
                        </span>
                        <span className="chip" style={{ fontSize: 10, padding: '0 6px' }}>{ev.category}</span>
                        <strong style={{ fontSize: 12.5, color: 'var(--text-bright)' }}>{ev.title}</strong>
                      </div>
                      <div className="chronicle-event-summary">{ev.summary}</div>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
