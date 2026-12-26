import { useEffect, useState } from 'react';
import { Network, Sparkles, Search as SearchIcon } from 'lucide-react';
import { api } from '../../api/client';
import { useI18n } from '../../i18n';
import { useWorkspaceCore } from '../../state/workspaceStore';
import type { SearchResponse } from '../../types/vault';

export function SearchPanel() {
  const { tx } = useI18n();
  const {
    config,
    openFile,
    openGraph3D,
    setGraphHighlightPaths,
    searchSeedQuery,
    setSearchSeedQuery,
    includePast,
    notify,
  } = useWorkspaceCore();

  const [query, setQuery] = useState(searchSeedQuery);
  const [mode, setMode] = useState<'hybrid' | 'text'>('hybrid');
  const [category, setCategory] = useState('전체');
  const [useGraph, setUseGraph] = useState(true);
  const [loading, setLoading] = useState(false);
  const [data, setData] = useState<SearchResponse | null>(null);

  useEffect(() => {
    if (searchSeedQuery) {
      setQuery(searchSeedQuery);
      setSearchSeedQuery('');
    }
  }, [searchSeedQuery, setSearchSeedQuery]);

  const runSearch = async (overrideQuery?: string) => {
    const q = (overrideQuery ?? query).trim();
    if (!q) {
      setData(null);
      setGraphHighlightPaths([]);
      return;
    }
    setLoading(true);
    try {
      const res = await api.search(q, mode, category === '전체' ? '' : category, useGraph, includePast);
      setData(res);
    } catch (err) {
      notify(`${tx('검색 오류', 'Search error')}: ${String(err)}`, 'error');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const id = window.setTimeout(() => {
      if (query.trim().length >= 1) void runSearch(query);
      else setData(null);
    }, 280);
    return () => window.clearTimeout(id);
  }, [query, mode, category, useGraph, includePast]);

  const highlightIn3D = () => {
    const paths = (data?.results || []).map((r) => r.path).filter(Boolean);
    setGraphHighlightPaths(paths);
    openGraph3D({ split: 'row' });
    notify(tx(`3D 그래프에서 검색 결과 ${paths.length}건을 강조 표시했습니다.`, `Highlighted ${paths.length} search results in 3D graph.`));
  };

  const categories = ['전체', ...(config?.categories || [])];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}>
      <div className="sidebar-header">
        <span className="sidebar-title">{tx('검색', 'Search')}</span>
        <button
          className={`chip ${mode === 'hybrid' ? 'active' : ''}`}
          onClick={() => setMode(mode === 'hybrid' ? 'text' : 'hybrid')}
          title={
            tx(
              '내장 Zero-Model 의미·그래프 하이브리드 검색 (Ollama/API 연결 시 신경망 임베딩 자동 추가)',
              'Built-in Zero-Model semantic + graph hybrid search (auto-boosts with Ollama/API embeddings when configured)'
            )
          }
        >
          <Sparkles size={11} />
          {mode === 'hybrid' ? tx('AI 의미', 'Semantic') : tx('텍스트', 'Text')}
        </button>
      </div>

      <div style={{ padding: '8px', display: 'flex', flexDirection: 'column', gap: 7, borderBottom: '1px solid var(--border-subtle)' }}>
        <div style={{ display: 'flex', gap: 5 }}>
          <input
            autoFocus
            className="ui-input"
            placeholder={mode === 'hybrid' ? tx('의미·키워드로 노트 검색...', 'Search by meaning or keyword...') : tx('제목·본문 키워드 검색...', 'Search title or text...')}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && void runSearch()}
          />
          <button className="icon-btn" title={tx('검색', 'Search')} onClick={() => void runSearch()}>
            <SearchIcon size={14} />
          </button>
        </div>

        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
          {categories.map((cat) => (
            <button
              key={cat}
              className={`chip ${category === cat ? 'active' : ''}`}
              onClick={() => setCategory(cat)}
            >
              {cat === '전체' ? tx('전체', 'All') : cat}
            </button>
          ))}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 11.5 }}>
          {mode === 'hybrid' ? (
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5, color: 'var(--text-muted)', cursor: 'pointer' }}>
              <input type="checkbox" checked={useGraph} onChange={(e) => setUseGraph(e.target.checked)} />
              {tx('연결된 노트까지 확장 검색', 'Include linked notes')}
            </label>
          ) : (
            <span style={{ color: 'var(--text-faint)' }}>{data?.engine || 'SQLite FTS5 BM25'}</span>
          )}
          {data && data.results.length > 0 && (
            <button className="chip accent" onClick={highlightIn3D}>
              <Network size={11} />
              {tx('3D 강조', '3D Highlight')} ({data.results.length})
            </button>
          )}
        </div>
      </div>

      <div className="inspector-body">
        {loading && (
          <div style={{ fontSize: 12.5, color: 'var(--text-faint)', textAlign: 'center', padding: 12 }}>
            {tx('검색 중...', 'Searching...')}
          </div>
        )}
        {!loading && data && data.results.length === 0 && (
          <div style={{ fontSize: 12.5, color: 'var(--text-faint)', textAlign: 'center', padding: 16 }}>
            {tx('검색 결과가 없습니다.', 'No results found.')}
          </div>
        )}
        {!loading && data?.engine && mode === 'hybrid' && (
          <div style={{ fontSize: 10.5, color: 'var(--text-faint)', padding: '2px 4px 6px' }}>
            {data.engine}
            {data.fallback_reason ? ` · ${tx('임베딩 폴백', 'fallback')}` : ''}
          </div>
        )}
        {!loading &&
          data?.results.map((hit, idx) => (
            <div
              key={`${hit.path}_${idx}`}
              className="insp-card"
              onClick={() => openFile(hit.path, hit.line ? { targetLine: hit.line } : undefined)}
            >
              <div className="insp-card-title">{hit.title}</div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginBottom: 4 }}>
                <span className="chip">{hit.category}</span>
                {hit.matched_section && <span className="chip">{hit.matched_section}</span>}
                {hit.similarity > 0 && <span className="chip accent">{tx('유사', 'Sim')} {hit.similarity.toFixed(2)}</span>}
                {hit.graph_boosted && <span className="chip ok">{tx('연결 추천', 'Linked')}</span>}
              </div>
              <div className="insp-card-sub">{hit.matched_chunk || hit.summary}</div>
            </div>
          ))}
        {!loading && data?.bridge_paths && data.bridge_paths.length > 0 && (
          <div className="insp-card" style={{ cursor: 'default' }}>
            <div className="insp-card-title">{tx('지식 그래프 연결 경로', 'Graph Bridge Paths')}</div>
            {data.bridge_paths.slice(0, 4).map((bp, i) => (
              <div key={i} className="insp-card-sub">
                ({bp.hops}-Hop) {bp.nodes.join(' → ')}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
