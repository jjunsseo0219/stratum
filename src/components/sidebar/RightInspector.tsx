import { useEffect, useRef, useState } from 'react';
import {
  Archive,
  History,
  Link2,
  List,
  MessageSquare,
  Network,
  Plus,
  Sparkles,
  Tag,
  X,
} from 'lucide-react';
import * as d3Force from 'd3-force';
import { api } from '../../api/client';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';
import { AiChatPanel } from './AiChatPanel';
import type {
  LocalGraphData,
  PropertyCountItem,
  RelatedNoteItem,
  RightPanelMode,
  TagCountItem,
  TimelineEvent,
  WikilinkSuggestion,
} from '../../types/vault';

function LocalMiniGraph({ path }: { path: string }) {
  const { tx } = useI18n();
  const { openFile } = useWorkspace();
  const [data, setData] = useState<LocalGraphData | null>(null);
  const [depth, setDepth] = useState<1 | 2>(1);
  const [positions, setPositions] = useState<Record<string, { x: number; y: number }>>({});
  const svgRef = useRef<SVGSVGElement | null>(null);

  useEffect(() => {
    let alive = true;
    api
      .localGraph(path, depth)
      .then((res) => {
        if (alive) setData(res);
      })
      .catch(() => {
        if (alive) setData(null);
      });
    return () => {
      alive = false;
    };
  }, [path, depth]);

  useEffect(() => {
    if (!data || data.nodes.length === 0) return;
    type SimNode = { id: string; hop: number; x?: number; y?: number; vx?: number; vy?: number };
    const simNodes: SimNode[] = data.nodes.map((n, i) => {
      const ang = (Math.PI * 2 * i) / Math.max(1, data.nodes.length);
      return {
        id: n.id,
        hop: n.hop,
        x: n.hop === 0 ? 130 : 130 + Math.cos(ang) * (n.hop === 1 ? 62 : 102),
        y: n.hop === 0 ? 115 : 115 + Math.sin(ang) * (n.hop === 1 ? 62 : 102),
      };
    });
    const simLinks = data.edges.map((e) => ({ source: e.source, target: e.target }));
    const sim = d3Force
      .forceSimulation(simNodes as d3Force.SimulationNodeDatum[])
      .force('link', d3Force.forceLink(simLinks).id((d: unknown) => (d as SimNode).id).distance(54).strength(0.6))
      .force('charge', d3Force.forceManyBody().strength(-130))
      .force('center', d3Force.forceCenter(130, 115))
      .stop();
    for (let i = 0; i < 120; i++) sim.tick();
    const map: Record<string, { x: number; y: number }> = {};
    for (const n of simNodes) {
      map[n.id] = {
        x: Math.max(18, Math.min(242, n.x ?? 130)),
        y: Math.max(18, Math.min(212, n.y ?? 115)),
      };
    }
    setPositions(map);
  }, [data]);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
          {tx('노드', 'Nodes')} {data?.nodes.length ?? 0} · {tx('링크', 'Links')} {data?.edges.length ?? 0}
        </span>
        <div style={{ display: 'flex', gap: 4 }}>
          <button className={`chip ${depth === 1 ? 'active' : ''}`} onClick={() => setDepth(1)}>{tx('직접 연결', '1-Step')}</button>
          <button className={`chip ${depth === 2 ? 'active' : ''}`} onClick={() => setDepth(2)}>{tx('2단계 연결', '2-Step')}</button>
        </div>
      </div>
      <div style={{ background: 'var(--bg-abyss)', border: '1px solid var(--border-subtle)', borderRadius: 8, overflow: 'hidden' }}>
        <svg ref={svgRef} viewBox="0 0 260 230" width="100%" height={230}>
          {data?.edges.map((e, i) => {
            const s = positions[e.source];
            const t = positions[e.target];
            if (!s || !t) return null;
            const w = typeof e.weight === 'number' ? Math.min(1, Math.max(0.15, e.weight)) : 0.35;
            return (
              <line
                key={i}
                x1={s.x}
                y1={s.y}
                x2={t.x}
                y2={t.y}
                stroke={e.hop === 1 ? 'var(--color-accent-border)' : 'rgba(163,163,163,0.35)'}
                strokeWidth={0.9 + w * 1.8}
                strokeOpacity={e.hop === 1 ? 0.35 + w * 0.62 : 0.25 + w * 0.45}
              />
            );
          })}
          {data?.nodes.map((n) => {
            const p = positions[n.id];
            if (!p) return null;
            const r = n.hop === 0 ? 7.5 : n.hop === 1 ? 5 : 3.8;
            return (
              <g key={n.id} style={{ cursor: 'pointer' }} onClick={() => openFile(n.id)}>
                <circle cx={p.x} cy={p.y} r={r} fill={n.hop === 0 ? 'var(--color-lavender)' : n.color} stroke="#171717" strokeWidth={1.2} />
                <text
                  x={p.x}
                  y={p.y + r + 9}
                  textAnchor="middle"
                  fill={n.hop === 0 ? '#efefef' : '#a3a3a3'}
                  fontSize={n.hop === 0 ? 9.5 : 8}
                >
                  {n.stem.length > 14 ? n.stem.slice(0, 14) + '…' : n.stem}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}

export function RightInspector() {
  const { tx } = useI18n();
  const {
    rightMode,
    setRightMode,
    inspectedNotePath,
    buffers,
    openFile,
    openWikilink,
    jumpToLine,
    insertTextIntoActiveEditor,
    setLeftOpen,
    setLeftMode,
    setSearchSeedQuery,
    setRightOpen,
    setTimelineTarget,
    hasUiContribution,
  } = useWorkspace();
  const chatPluginEnabled = hasUiContribution('inspector-chat');

  useEffect(() => {
    if (!chatPluginEnabled && rightMode === 'chat') {
      setRightMode('backlinks');
    }
  }, [chatPluginEnabled, rightMode, setRightMode]);

  const activeNotePath = inspectedNotePath;

  const [related, setRelated] = useState<{ source: string; items: RelatedNoteItem[] }>({ source: '', items: [] });
  const [suggestions, setSuggestions] = useState<WikilinkSuggestion[]>([]);
  const [tags, setTags] = useState<TagCountItem[]>([]);
  const [propsList, setPropsList] = useState<PropertyCountItem[]>([]);
  const [timeline, setTimeline] = useState<TimelineEvent[]>([]);

  const activeBuf = activeNotePath ? buffers[activeNotePath] : undefined;
  const note = activeBuf?.detail;

  useEffect(() => {
    if (rightMode === 'ai' && activeNotePath) {
      api
        .relatedNotes(activeNotePath, 8)
        .then(setRelated)
        .catch(() => setRelated({ source: '', items: [] }));
      api
        .suggestLinks(activeNotePath, activeBuf?.draft || '', 6)
        .then((r) => setSuggestions(r.suggestions))
        .catch(() => setSuggestions([]));
    } else if (rightMode === 'timeline' && activeNotePath) {
      api
        .noteTimeline(activeNotePath)
        .then((r) => setTimeline(r.events))
        .catch(() => setTimeline([]));
    } else if (rightMode === 'tags') {
      api.tags().then((r) => setTags(r.tags)).catch(() => setTags([]));
    } else if (rightMode === 'properties') {
      api.properties().then((r) => setPropsList(r.properties)).catch(() => setPropsList([]));
    }
  }, [rightMode, activeNotePath, activeBuf?.detail.mtime]);

  const tabItems: { id: RightPanelMode; label: string; icon: React.ReactNode }[] = [
    { id: 'backlinks', label: tx('백링크', 'Backlinks'), icon: <Link2 size={13.5} style={{ transform: 'rotate(180deg)' }} /> },
    { id: 'outgoing', label: tx('나가는 링크', 'Outgoing Links'), icon: <Link2 size={13.5} /> },
    { id: 'local-graph', label: tx('로컬 그래프', 'Local Graph'), icon: <Network size={13.5} /> },
    { id: 'timeline', label: tx('문서 연대기', 'Note Timeline'), icon: <History size={13.5} /> },
    ...(chatPluginEnabled ? [{ id: 'chat' as RightPanelMode, label: tx('AI 채팅', 'AI Chat'), icon: <MessageSquare size={13.5} /> }] : []),
    { id: 'ai', label: tx('AI 추천', 'AI Suggest'), icon: <Sparkles size={13.5} /> },
    { id: 'outline', label: tx('개요', 'Outline'), icon: <List size={13.5} /> },
    { id: 'tags', label: tx('태그', 'Tags'), icon: <Tag size={13.5} /> },
    { id: 'properties', label: tx('속성', 'Properties'), icon: <Archive size={13.5} /> },
  ];

  const curTitle = tabItems.find((t) => t.id === rightMode)?.label || '';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}>
      <div className="sidebar-header">
        <span className="sidebar-title">{curTitle}</span>
        <button className="icon-btn" title={tx('우측 패널 닫기', 'Close Right Panel')} onClick={() => setRightOpen(false)}>
          <X size={14} />
        </button>
      </div>

      <div className="inspector-tabs">
        {tabItems.map((t) => (
          <button
            key={t.id}
            className={`icon-btn ${rightMode === t.id ? 'active' : ''}`}
            title={t.label}
            onClick={() => setRightMode(t.id)}
            style={{ flexShrink: 0 }}
          >
            {t.icon}
          </button>
        ))}
      </div>

      <div className="inspector-body" style={rightMode === 'chat' ? { padding: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' } : undefined}>
        {rightMode === 'chat' && <AiChatPanel />}

        {rightMode === 'backlinks' && (
          <>
            {!note && <div className="insp-card-sub">{tx('노트를 열면 백링크가 표시됩니다.', 'Open a note to view backlinks.')}</div>}
            {note && note.backlinks.length === 0 && (
              <div className="insp-card-sub">{tx('이 노트를 참조하는 문서가 아직 없습니다.', 'No notes link to this note yet.')}</div>
            )}
            {note?.backlinks.map((b, i) => (
              <div
                key={`${b.source_path}_${i}`}
                className="insp-card"
                onClick={() => openFile(b.source_path, { targetLine: b.line })}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                  <div className="insp-card-title">{b.source_title}</div>
                  <span className="chip">{b.category}</span>
                </div>
                <div className="insp-card-sub">L{b.line}: {b.context}</div>
              </div>
            ))}
          </>
        )}

        {rightMode === 'outgoing' && (
          <>
            {!note && <div className="insp-card-sub">{tx('노트를 열면 나가는 링크가 표시됩니다.', 'Open a note to view outgoing links.')}</div>}
            {note && note.outgoing.filter((o) => !o.is_asset).length === 0 && (
              <div className="insp-card-sub">{tx('나가는 위키링크가 없습니다.', 'No outgoing wikilinks.')}</div>
            )}
            {note?.outgoing
              .filter((o) => !o.is_asset)
              .map((lk, i) => (
                <div
                  key={`${lk.raw}_${i}`}
                  className="insp-card"
                  onClick={() => (lk.resolved_path ? openFile(lk.resolved_path) : void openWikilink(lk.target))}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                    <div className="insp-card-title">{lk.alias || lk.target}</div>
                    <span className={`chip ${lk.resolved_path ? 'ok' : 'warn'}`}>
                      {lk.resolved_path ? '연결됨' : '미생성'}
                    </span>
                  </div>
                  <div className="insp-card-sub">L{lk.line}: [[{lk.raw}]]</div>
                </div>
              ))}
          </>
        )}

        {rightMode === 'local-graph' && (
          activeNotePath ? (
            <LocalMiniGraph path={activeNotePath} />
          ) : (
            <div className="insp-card-sub">노트를 열면 로컬 그래프가 표시됩니다.</div>
          )
        )}

        {rightMode === 'ai' && (
          <>
            {!note && <div className="insp-card-sub">노트를 열면 로컬 AI 추천을 계산합니다.</div>}
            {note && (
              <>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                  <span style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--text-muted)' }}>
                    {tx('위키링크 자동 추천', 'Suggested Wikilinks')}
                  </span>
                  <span className="chip accent">{tx('로컬 분석', 'Local')}</span>
                </div>
                {suggestions.length === 0 && (
                  <div className="insp-card-sub">추가 추천할 미연결 노트가 없습니다.</div>
                )}
                {suggestions.map((s) => (
                  <div key={s.path} className="insp-card" style={{ cursor: 'default' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                      <span
                        className="insp-card-title"
                        style={{ cursor: 'pointer', flex: 1 }}
                        onClick={() => openFile(s.path)}
                      >
                        {s.title}
                      </span>
                      <button
                        className="chip accent"
                        title="현재 커서 위치에 위키링크 삽입"
                        onClick={() => insertTextIntoActiveEditor(s.insert_text)}
                      >
                        <Plus size={11} />
                        삽입
                      </button>
                    </div>
                    <div className="insp-card-sub">{s.reason}</div>
                  </div>
                ))}

                <div style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--text-muted)', marginTop: 8 }}>
                  {tx('유사 노트', 'Related Notes')} (
                  {related.source === 'local-lsa'
                    ? tx('로컬 LSA 의미', 'Local LSA Semantic')
                    : related.source === 'embeddinggemma-2' || related.source === 'ollama' || related.source === 'openai-compatible'
                      ? tx('AI 의미 기반', 'Semantic')
                      : related.source === 'tag-graph-jaccard'
                        ? tx('태그·링크 기반', 'Tags & Links')
                        : tx('로컬', 'Local')}
                  )
                </div>
                {related.items.map((item) => (
                  <div key={item.path} className="insp-card" onClick={() => openFile(item.path)}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                      <span className="insp-card-title">{item.title}</span>
                      <span className="chip accent">{item.similarity.toFixed(2)}</span>
                    </div>
                    <div style={{ display: 'flex', gap: 4, marginBottom: 3 }}>
                      <span className="chip">{item.category}</span>
                      {item.already_linked && <span className="chip ok">이미 연결</span>}
                    </div>
                    {item.summary && <div className="insp-card-sub">{item.summary}</div>}
                  </div>
                ))}
              </>
            )}
          </>
        )}

        {rightMode === 'outline' && (
          <>
            {!note && <div className="insp-card-sub">노트를 열면 목차가 표시됩니다.</div>}
            {note && note.headings.length === 0 && (
              <div className="insp-card-sub">헤딩(#)이 없습니다.</div>
            )}
            {note?.headings.map((h, i) => (
              <div
                key={`${h.line}_${i}`}
                className="tree-row"
                style={{ paddingLeft: 8 + (h.level - 1) * 12 }}
                onClick={() => jumpToLine(h.line)}
              >
                <span style={{ color: 'var(--text-faint)', fontSize: 10.5 }}>H{h.level}</span>
                <span className="tree-row-name">{h.text}</span>
              </div>
            ))}
          </>
        )}

        {rightMode === 'timeline' && (
          <>
            {!activeNotePath && <div className="insp-card-sub">노트를 열면 문서 연대기가 표시됩니다.</div>}
            {activeNotePath && (
              <>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                    총 {timeline.length}개 시점 (클릭 시 Diff)
                  </span>
                  {timeline.length > 0 && (
                    <button
                      className="chip accent"
                      onClick={() => setTimelineTarget({ path: activeNotePath, event: timeline[0] })}
                    >
                      전체 비교
                    </button>
                  )}
                </div>
                {timeline.length === 0 && (
                  <div className="insp-card-sub">아직 기록된 이력이 없습니다.</div>
                )}
                <div className="tl-list">
                  {timeline.map((ev) => (
                    <div
                      key={ev.id}
                      className="tl-item"
                      onClick={() => setTimelineTarget({ path: activeNotePath, event: ev })}
                    >
                      <span className={`tl-dot ${ev.source}`} />
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 5, marginBottom: 2 }}>
                          <span
                            className={`chip ${
                              ev.source === 'git'
                                ? 'accent'
                                : ev.source === 'past'
                                  ? 'warn'
                                  : ev.source === 'proposal'
                                    ? ev.proposal_status === 'rejected'
                                      ? 'warn'
                                      : ev.user_modified
                                        ? 'accent'
                                        : 'ok'
                                    : 'ok'
                            }`}
                            style={{ fontSize: 10, padding: '0 6px' }}
                          >
                            {ev.source === 'git'
                              ? 'Git'
                              : ev.source === 'past'
                                ? 'past/'
                                : ev.source === 'proposal'
                                  ? ev.proposal_status === 'rejected'
                                    ? 'AI 거절'
                                    : ev.user_modified
                                      ? 'AI 수정'
                                      : ev.decided_by === 'auto'
                                        ? 'AI 자동'
                                        : 'AI 수락'
                                  : '자동저장'}
                          </span>
                          <span style={{ fontSize: 11, color: 'var(--text-faint)' }}>{ev.date}</span>
                        </div>
                        <div style={{ fontSize: 12, color: 'var(--text-normal)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {ev.label}
                        </div>
                        {(ev.source === 'git' || ev.source === 'proposal') && (ev.added || ev.removed) ? (
                          <div style={{ fontSize: 10.5, marginTop: 2, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                            <span style={{ color: 'rgb(var(--color-green-rgb))' }}>+{ev.added ?? 0}</span>
                            <span style={{ color: 'rgb(var(--color-red-rgb))' }}>-{ev.removed ?? 0}</span>
                            {ev.user_modified && (
                              <span style={{ color: 'var(--color-lavender)' }}>
                                내 수정 +{ev.user_edit_stats?.added ?? 0}/-{ev.user_edit_stats?.removed ?? 0}
                              </span>
                            )}
                          </div>
                        ) : null}
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}
          </>
        )}

        {rightMode === 'tags' && (
          <>
            {tags.map((t) => (
              <div
                key={t.tag}
                className="tree-row"
                onClick={() => {
                  setLeftOpen(true);
                  setLeftMode('search');
                  setSearchSeedQuery(t.tag);
                }}
              >
                <span className="chip accent">#{t.tag}</span>
                <span style={{ flex: 1 }} />
                <span className="tree-row-count">{t.count}</span>
              </div>
            ))}
            {tags.length === 0 && <div className="insp-card-sub">태그가 없습니다.</div>}
          </>
        )}

        {rightMode === 'properties' && (
          <>
            {note && (
              <div className="insp-card" style={{ cursor: 'default' }}>
                <div className="insp-card-title">현재 파일 속성</div>
                <div className="insp-card-sub">단어 {note.word_count.toLocaleString()} · 문자 {note.char_count.toLocaleString()}</div>
                <div className="insp-card-sub">수정 {note.mtime_str}</div>
                {note.schema_issues.length > 0 && (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 4 }}>
                    {note.schema_issues.map((iss) => (
                      <span key={iss} className="chip warn">{iss}</span>
                    ))}
                  </div>
                )}
              </div>
            )}
            <div style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--text-muted)', marginTop: 4 }}>
              볼트 전체 속성 ({propsList.length})
            </div>
            {propsList.map((p) => (
              <div key={p.key} className="insp-card" style={{ cursor: 'default' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span className="insp-card-title">{p.key}</span>
                  <span className="chip">{p.count}</span>
                </div>
                {p.samples.length > 0 && (
                  <div className="insp-card-sub">{p.samples.slice(0, 3).join(' · ')}</div>
                )}
              </div>
            ))}
          </>
        )}
      </div>
    </div>
  );
}
